"""System permission catalogue and system role templates (PRD section 3.3).

This is reference data, not demonstration data. The platform Super Administrator is not
a company role: it is ``users.is_platform_admin``.
"""

from __future__ import annotations

PERMISSIONS: dict[str, str] = {
    # company & people
    "company.view": "View company profile",
    "company.manage": "Edit company profile and settings",
    "user.view": "View company members",
    "user.manage": "Invite members, change roles, activate/deactivate memberships",
    "role.manage": "Create and edit custom roles",
    "department.manage": "Create, edit and archive departments",
    # equipment
    "equipment.view": "View equipment, documents and maintenance history",
    "equipment.manage": "Register, edit and archive equipment; regenerate QR codes",
    # maintenance requests & plans
    "maintenance_request.view": "View maintenance requests",
    "maintenance_request.create": "Submit maintenance requests",
    "maintenance_request.review": "Review, approve, reject and convert maintenance requests",
    "maintenance_plan.view": "View preventive maintenance plans",
    "maintenance_plan.manage": "Create and edit preventive maintenance plans",
    # work orders
    "work_order.view": "View work orders",
    "work_order.create": "Create work orders",
    "work_order.assign": "Assign technicians to work orders",
    "work_order.manage": "Edit any work order, change any status, cancel",
    "work_order.execute": "Update status and checklist of work orders assigned to oneself",
    "intervention.record": "Record interventions, labour time and parts used",
    # inventory
    "spare_part.view": "View spare parts and stock",
    "spare_part.manage": "Register and edit spare parts",
    "inventory.transact": "Record receipts, returns and adjustments",
    # analytics & admin
    "analytics.view": "View dashboards, KPIs and reports",
    "report.export": "Export CSV reports",
    "audit.view": "View the audit log",
    # iot (V1.5)
    "iot.view": "View IoT devices, sensors and alerts",
    "iot.manage": "Register IoT devices and sensors",
    "anomaly.acknowledge": "Acknowledge and resolve anomaly alerts",
}

_ALL = set(PERMISSIONS)

ROLE_TEMPLATES: dict[str, dict] = {
    "company_admin": {
        "name": "Company Administrator",
        "description": "Manages the company workspace, members, roles and settings",
        "permissions": _ALL,
    },
    "maintenance_manager": {
        "name": "Maintenance Manager",
        "description": "Organises maintenance operations, plans, work orders and spare parts",
        "permissions": _ALL
        - {"company.manage", "user.manage", "role.manage", "department.manage", "audit.view"},
    },
    "technician": {
        "name": "Technician",
        "description": "Executes assigned work orders and submits maintenance requests",
        "permissions": {
            "company.view", "user.view", "equipment.view",
            "maintenance_request.view", "maintenance_request.create",
            "maintenance_plan.view", "work_order.view", "work_order.execute",
            "intervention.record", "spare_part.view", "iot.view",
        },
    },
    "viewer": {
        "name": "Viewer",
        "description": "Read-only access to dashboards, equipment, history and reports",
        "permissions": {
            "company.view", "equipment.view", "maintenance_request.view",
            "maintenance_plan.view", "work_order.view", "spare_part.view",
            "analytics.view", "iot.view",
        },
    },
}

for _key, _template in ROLE_TEMPLATES.items():
    _unknown = set(_template["permissions"]) - _ALL
    if _unknown:  # pragma: no cover - guards against typos at import time
        raise ValueError(f"template {_key} references unknown permissions {_unknown}")
