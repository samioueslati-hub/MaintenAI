from fastapi import APIRouter

from app.api.v1.routes import auth, companies, equipment, groups, invitations, me, members, roles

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
