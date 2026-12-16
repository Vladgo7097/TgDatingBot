from aiogram import Router, F
from telegram.admin.filters import admin
from . import panel, admins, support, ai_review, participants

def setup_admin_handlers() -> Router:
    router = Router()
    router.message.filter(admin.IsAdmin(), F.chat.type == "private")
    router.callback_query.filter(admin.IsAdmin(), F.message.chat.type == "private")
    
    router.include_router(panel.router)
    router.include_router(participants.router)
    router.include_router(admins.router)
    router.include_router(support.router)
    router.include_router(ai_review.router)
    
    return router
