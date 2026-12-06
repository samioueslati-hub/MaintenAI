"""Import every model so Base.metadata is complete (Alembic, tests)."""

from app.models.auth import AuthSession, AuthThrottle, RefreshToken
from app.models.equipment import Department, Equipment, EquipmentCategory, EquipmentDocument
from app.models.identity import (
    Company,
    CompanyCounter,
    CompanyInvitation,
    CompanyMembership,
    PasswordResetToken,
    Permission,
    Role,
    RolePermission,
    SystemRoleTemplate,
    SystemRoleTemplatePermission,
    User,
)
from app.models.inventory import InterventionPart, InventoryTransaction, SparePart
from app.models.iot import AnomalyAlert, IoTDevice, Sensor, SensorMeasurement
from app.models.maintenance import (
    MaintenancePlan,
    MaintenancePlanTask,
    MaintenanceRequest,
    MaintenanceRequestAttachment,
    MaintenanceRequestStatusHistory,
)
from app.models.notifications import AuditLog, Notification
from app.models.work_orders import (
    EquipmentDowntimeEvent,
    Intervention,
    WorkOrder,
    WorkOrderAssignment,
    WorkOrderComment,
    WorkOrderStatusHistory,
    WorkOrderTask,
)

# Migration groups, in dependency order. Used by scripts/autogen_groups.py when the
# initial migrations were generated, and by tests to assert every table is covered.
MIGRATION_GROUPS: dict[str, list[str]] = {
    "identity": [
        "users", "companies", "permissions", "system_role_templates",
        "system_role_template_permissions", "password_reset_tokens", "roles",
        "role_permissions", "company_memberships", "company_invitations", "company_counters",
    ],
    "equipment": ["departments", "equipment_categories", "equipment", "equipment_documents"],
    "maintenance": [
        "maintenance_requests", "maintenance_request_status_history",
        "maintenance_request_attachments", "maintenance_plans", "maintenance_plan_tasks",
    ],
    "work_orders": [
        "work_orders", "work_order_status_history", "work_order_assignments",
        "work_order_tasks", "work_order_comments", "interventions", "equipment_downtime_events",
    ],
    "inventory": ["spare_parts", "intervention_parts", "inventory_transactions"],
    "notifications_audit": ["notifications", "audit_logs"],
    "iot": ["iot_devices", "sensors", "sensor_measurements", "anomaly_alerts"],
    "auth": ["auth_sessions", "refresh_tokens", "auth_throttle"],
}

__all__ = [
    "AnomalyAlert", "AuditLog", "AuthSession", "AuthThrottle", "RefreshToken", "Company", "CompanyCounter", "CompanyInvitation",
    "CompanyMembership", "Department", "Equipment", "EquipmentCategory", "EquipmentDocument",
    "EquipmentDowntimeEvent", "Intervention", "InterventionPart", "InventoryTransaction",
    "IoTDevice", "MIGRATION_GROUPS", "MaintenancePlan", "MaintenancePlanTask",
    "MaintenanceRequest", "MaintenanceRequestAttachment", "MaintenanceRequestStatusHistory",
    "Notification", "PasswordResetToken", "Permission", "Role", "RolePermission", "Sensor",
    "SensorMeasurement", "SparePart", "SystemRoleTemplate", "SystemRoleTemplatePermission",
    "User", "WorkOrder", "WorkOrderAssignment", "WorkOrderComment", "WorkOrderStatusHistory",
    "WorkOrderTask",
]
