from aiogram import Router
from telegram.admin.filters import admin
from . import panel, moderation, admins, support, ai_review, participants, new_features

def setup_admin_handlers() -> Router:
    router = Router()
    router.message.filter(admin.IsAdmin())
    router.callback_query.filter(admin.IsAdmin())
    
    router.include_router(panel.router)
    router.include_router(participants.router)
    router.include_router(new_features.router)
    router.include_router(moderation.router)
    router.include_router(admins.router)
    router.include_router(support.router)
    router.include_router(ai_review.router)
    
    return router
