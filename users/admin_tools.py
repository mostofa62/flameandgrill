from io import StringIO

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods


ALLOWED_SEEDS = {
    "seed_groups": {
        "label": "Seed groups",
        "description": (
            "Create/update the customer and customer manager groups and permissions. "
            "Safe to re-run. Does not create demo accounts."
        ),
    },
    "seed_menu": {
        "label": "Seed menu",
        "description": (
            "Create/update the default categories and dishes. Safe for initial load. "
            "Re-running resets seeded dish fields (price/description/availability/popular/prep time) "
            "to the seed values but does not delete custom items or touch images."
        ),
    },
}


@admin.site.admin_view
@require_http_methods(["GET", "POST"])
def seed_tools(request):
    if not request.user.is_superuser:
        raise PermissionDenied

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "all":
            commands = ["seed_groups", "seed_menu"]
        elif action in ALLOWED_SEEDS:
            commands = [action]
        else:
            messages.error(request, "Unknown seed action.")
            return redirect("admin_seed_tools")

        outputs = []
        for command in commands:
            out = StringIO()
            err = StringIO()
            try:
                call_command(command, stdout=out, stderr=err)
            except Exception as exc:
                err_text = err.getvalue().strip()
                out_text = out.getvalue().strip()
                detail = err_text or out_text or str(exc)
                messages.error(request, f"{command} failed: {detail}")
                outputs.append({"command": command, "ok": False, "output": detail})
            else:
                text = (out.getvalue() or err.getvalue() or "Done.").strip()
                messages.success(request, f"{command}: {text}")
                outputs.append({"command": command, "ok": True, "output": text})

        request.session["seed_tools_last_outputs"] = outputs
        return redirect("admin_seed_tools")

    outputs = request.session.pop("seed_tools_last_outputs", [])
    return render(
        request,
        "admin/seed_tools.html",
        {
            **admin.site.each_context(request),
            "title": "Seed initial data",
            "seed_actions": ALLOWED_SEEDS,
            "outputs": outputs,
        },
    )
