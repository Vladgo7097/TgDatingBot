from aiogram import Router
from telegram.admin.filters import admin
from . import panel, moderation, admins, support, ai_review, widget_stats

def setup_admin_handlers() -> Router:
    router = Router()
    router.message.filter(admin.IsAdmin())
    router.callback_query.filter(admin.IsAdmin())
    
    router.include_router(panel.router)
    router.include_router(moderation.router)
    router.include_router(admins.router)
    router.include_router(support.router)
    router.include_router(ai_review.router)
    router.include_router(widget_stats.router)
    
    return router
