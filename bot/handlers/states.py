"""States for multi-step Telegram interactions."""

from aiogram.fsm.state import State, StatesGroup


class BotStates(StatesGroup):
    waiting_faceit_nick = State()
    waiting_match_url = State()
    waiting_elo_goal = State()
    waiting_peak_elo = State()
    waiting_note_target_nick = State()
    waiting_note_tag = State()
    waiting_note_text = State()
    waiting_note_delete = State()
