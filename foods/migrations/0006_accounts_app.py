"""Give the accounts an app of their own by moving the tables sideways.

Django cannot relocate a model between apps on a live database, so rather than rebuild
anything this renames ``foods_user*`` to ``users_user*``: ids, password hashes, group
memberships, order links and admin log entries all stay exactly where they were, and the
content type row travels with them so the four ``*_user`` permissions keep working.

A freshly created database has no ``foods_user`` table at all — ``users.0001_initial``
builds the tables under their final names — so the whole migration is a no-op there.

Existing databases need one bootstrap step first, described in the README: Django refuses
to migrate while an applied migration (``admin.0001_initial``) has an unapplied parent
(``users.0001_initial``), so that row has to be recorded before this can run.
"""

from django.db import migrations

OLD_TABLE = "foods_user"
NEW_TABLE = "users_user"

TABLES = (
    ("foods_user", "users_user"),
    ("foods_user_groups", "users_user_groups"),
    ("foods_user_user_permissions", "users_user_user_permissions"),
)


def _run(connection, statements):
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


def _rename_pairs(reverse=False):
    pairs = [(new, old) for old, new in reversed(TABLES)] if reverse else list(TABLES)
    return pairs


def _renamable(connection, source, target):
    """Constraints, indexes and sequences that still carry the old table name.

    PostgreSQL renames a unique or primary-key constraint's index along with the
    constraint, so those index entries are skipped here — only the loose indexes and the
    id sequences are renamed separately.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT con.conname, tbl.relname FROM pg_constraint con "
            "JOIN pg_class tbl ON tbl.oid = con.conrelid WHERE con.conname LIKE %s",
            [f"%{source}%"],
        )
        rows = cursor.fetchall()
        constraints = [
            f'ALTER TABLE {table} RENAME CONSTRAINT "{name}" TO "{name.replace(source, target)}"'
            for name, table in rows
        ]
        constraint_names = {name for name, _ in rows}
        cursor.execute(
            "SELECT relname, relkind FROM pg_class "
            "WHERE relname LIKE %s AND relkind IN ('i', 'S') ORDER BY relname",
            [f"%{source}%"],
        )
        relations = []
        for name, kind in cursor.fetchall():
            if name in constraint_names:
                continue
            statement = "ALTER SEQUENCE" if kind == "S" else "ALTER INDEX"
            relations.append(f'{statement} "{name}" RENAME TO "{name.replace(source, target)}"')
    return constraints + relations


def _rename(connection, reverse=False):
    tables = connection.introspection.table_names()
    for source, destination in _rename_pairs(reverse):
        if source not in tables or destination in tables:
            continue
        _run(connection, [f"ALTER TABLE {source} RENAME TO {destination}"])
        _run(connection, _renamable(connection, source, destination))
        tables = connection.introspection.table_names()


def _move_content_type(apps, schema_editor, source, destination):
    """Let the ``user`` content type follow the model into its new app.

    Updating the row instead of deleting and recreating it keeps the add/change/delete/view
    permissions — and any group that already holds them — attached to the same accounts.
    """
    content_type = apps.get_model("contenttypes", "ContentType")
    manager = content_type.objects.using(schema_editor.connection.alias)
    retired = manager.filter(app_label=source, model="user")
    if not retired.exists():
        return
    if manager.filter(app_label=destination, model="user").exists():
        retired.delete()
        return
    retired.update(app_label=destination)


def move_accounts_to_users_app(apps, schema_editor):
    connection = schema_editor.connection
    tables = connection.introspection.table_names()
    if OLD_TABLE not in tables or NEW_TABLE in tables:
        return
    _rename(connection)
    _move_content_type(apps, schema_editor, "foods", "users")


def move_accounts_back_to_foods(apps, schema_editor):
    connection = schema_editor.connection
    tables = connection.introspection.table_names()
    if NEW_TABLE not in tables or OLD_TABLE in tables:
        return
    _move_content_type(apps, schema_editor, "users", "foods")
    _rename(connection, reverse=True)


class Migration(migrations.Migration):
    dependencies = [
        ("foods", "0005_custom_user"),
        ("users", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(move_accounts_to_users_app, move_accounts_back_to_foods),
    ]
