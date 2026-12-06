from fastapi import APIRouter

from app.api.v1.routes import (
    auth,
    companies,
    downtime,
    equipment,
    groups,
    invitations,
    maintenance_plans,
    maintenance_requests,
    me,
    members,
    reports,
    roles,
    spare_parts,
    work_orders,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(companies.router)
api_router.include_router(members.router)
api_router.include_router(invitations.router)
api_router.include_router(invitations.accept_router)
api_router.include_router(roles.router)
api_router.include_router(roles.catalogue_router)
api_router.include_router(groups.departments_router)
api_router.include_router(groups.categories_router)
api_router.include_router(equipment.router)
api_router.include_router(maintenance_requests.router)
api_router.include_router(work_orders.router)
api_router.include_router(maintenance_plans.router)
api_router.include_router(spare_parts.router)
api_router.include_router(downtime.router)
api_router.include_router(reports.router)
