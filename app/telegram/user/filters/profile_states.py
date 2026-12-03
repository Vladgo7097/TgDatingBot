from aiogram.filters import Filter
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from telegram.user.states.profile import ProfileStates

class InAnyProfileState(Filter):
    async def __call__(self, message: Message, state: FSMContext) -> bool:
        current_state = await state.get_state()
        if not current_state:
            return False
        # Платёжные и сервисные сообщения не должны съедаться сценарием анкеты
        # aiogram хранит неизвестные поля сервисных сообщений в extra,
        # поэтому прямое обращение к .subscription падает на обычных сообщениях
        if message.successful_payment or getattr(message, "subscription", None):
            return False

        return current_state.startswith("ProfileStates:")