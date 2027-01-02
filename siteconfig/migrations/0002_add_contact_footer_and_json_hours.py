import json

from django.db import migrations


DEFAULT_HOURS = {
    "mode": "everyday",
    "everyday": {"open": "11:00", "close": "23:00", "closed": False},
    "days": {
        "monday": {"open": "11:00", "close": "23:00", "closed": False},
        "tuesday": {"open": "11:00", "close": "23:00", "closed": False},
        "wednesday": {"open": "11:00", "close": "23:00", "closed": False},
        "thursday": {"open": "11:00", "close": "23:00", "closed": False},
        "friday": {"open": "11:00", "close": "23:00", "closed": False},
        "saturday": {"open": "11:00", "close": "23:00", "closed": False},
        "sunday": {"open": "11:00", "close": "23:00", "closed": False},
    },
}


def forwards(apps, schema_editor):
    table = "foods_sitesetting"
    vendor = schema_editor.connection.vendor
    default_json = json.dumps(DEFAULT_HOURS)

    cols = {
        c.name
        for c in schema_editor.connection.introspection.get_table_description(
            schema_editor.connection.cursor(), table
        )
    }
    with schema_editor.connection.cursor() as cursor:
        def add(col, ddl):
            if col not in cols:
                cursor.execute(ddl)

        add("contact_phone", f"ALTER TABLE {table} ADD COLUMN contact_phone varchar(50) NOT NULL DEFAULT ''")
        add("contact_email", f"ALTER TABLE {table} ADD COLUMN contact_email varchar(254) NOT NULL DEFAULT ''")
        add("address", f"ALTER TABLE {table} ADD COLUMN address varchar(255) NOT NULL DEFAULT ''")
        add("footer_markup", f"ALTER TABLE {table} ADD COLUMN footer_markup text NOT NULL DEFAULT ''")

    if vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT data_type FROM information_schema.columns
                WHERE table_name = %s AND column_name = 'opening_hours'
                """,
                [table],
            )
            row = cursor.fetchone()
            if row and row[0] in ("character varying", "text", "character"):
                # Convert old text hours to JSON. Preserve old text as legacy_text when present.
                cursor.execute(
                    f"""
                    ALTER TABLE {table}
                    ALTER COLUMN opening_hours TYPE jsonb
                    USING (
                        CASE
                            WHEN opening_hours IS NULL OR btrim(opening_hours::text) = '' THEN %s::jsonb
                            WHEN left(btrim(opening_hours::text), 1) = '{{' THEN opening_hours::text::jsonb
                            ELSE jsonb_build_object(
                                'mode', 'everyday',
                                'legacy_text', btrim(opening_hours::text),
                                'everyday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                'days', jsonb_build_object(
                                    'monday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'tuesday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'wednesday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'thursday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'friday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'saturday', jsonb_build_object('open','11:00','close','23:00','closed',false),
                                    'sunday', jsonb_build_object('open','11:00','close','23:00','closed',false)
                                )
                            )
                        END
                    )
                    """,
                    [default_json],
                )
    else:
        # SQLite/dev: normalize stored values to JSON strings where needed.
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(f"SELECT id, opening_hours FROM {table}")
            rows = cursor.fetchall()
        for pk, value in rows:
            if value is None:
                new_val = default_json
            elif isinstance(value, str):
                v = value.strip()
                if not v:
                    new_val = default_json
                elif v.startswith("{"):
                    new_val = v
                else:
                    new_val = json.dumps({**DEFAULT_HOURS, "legacy_text": v})
            elif isinstance(value, dict):
                new_val = json.dumps(value)
            else:
                new_val = default_json
            with schema_editor.connection.cursor() as cursor:
                cursor.execute(f"UPDATE {table} SET opening_hours=%s WHERE id=%s", [new_val, pk])


class Migration(migrations.Migration):
    dependencies = [
        ("siteconfig", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
