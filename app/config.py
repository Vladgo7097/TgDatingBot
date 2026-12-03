import os, json

from setup_logger import setup_logger
logger = setup_logger("main")

BASE_PATH = os.environ.get("BASE_PATH", "./app/")
config_path = BASE_PATH + "config.json"

# В Docker каталог app монтируется с хоста: config.json может отсутствовать.
# Тогда используем шаблон без секретов — токен/БД приходят из env.
if not os.path.isfile(config_path):
    fallback = BASE_PATH + "config.example.json"
    if os.path.isfile(fallback):
        config_path = fallback
        logger.warning("[config] config.json не найден, используется config.example.json")
    else:
        raise FileNotFoundError("[config] File config.json not found")

try:
    with open(config_path, "r", encoding="utf-8") as file:
        config = json.load(file)  
        
    # В проде токен передаётся через env; config.json остаётся только фолбэком
    BOT_TOKEN = os.environ.get("BOT_TOKEN") or config['bot_token']
    LIST_ADMIN_USER_ID = config['list_admin_user_id']
    SUBSCRIPTION_PRICE_3_DAYS = config['subscription_price_3_days']
    SUBSCRIPTION_PRICE_7_DAYS = config['subscription_price_7_days']
    SUBSCRIPTION_PRICE_30_DAYS = config['subscription_price_30_days']
    ANONYMOUS_PROFILE_PRICE = config.get('anonymous_profile_price', 100000)
    NOMINATIM_USER_AGENT = config.get('nominatim_user_agent', 'TgDatingBot/1.0')
    FREE_VIEW_LIMIT = config.get('free_view_limit', 5)
    MATCH_MESSAGE_EFFECT_ID = config.get('match_message_effect_id', '5046509860389126442')
    MENU_EMOJI = config.get('menu_emoji', {})
    PROFILE_MENU_EMOJI = config.get('profile_menu_emoji', {})
    PROFILE_SECTION_EMOJI = config.get('profile_section_emoji', {})
    SEX_EMOJI = config.get('sex_emoji', {})
    ANON_TERMS_EMOJI = config.get('anon_terms_emoji', {})
    FORM_CANCELLED_EMOJI = config.get('form_cancelled_emoji', '')
    WELCOME_EMOJI = config.get('welcome_emoji', '')
    DOCS_HEADING_EMOJI = config.get('docs_heading_emoji', '')
    GEO_EMOJI = config.get('geo_emoji', '')
    PREMIUM_BADGE_EMOJI = config.get('premium_badge_emoji', '5211137245335034133')
    SUBSCRIPTION_BUY_EMOJI = config.get('subscription_buy_emoji', '5458870142924526130')
    ABOUT_EMOJI = config.get('about_emoji', {})
    SUBSCRIPTION_FEATURE_EMOJI = config.get('subscription_feature_emoji', {})
    PROFILE_ACTION_EMOJI = config.get('profile_action_emoji', {
        'like': '5220205699413354141',
        'dislike': '5219811545969636235',
        'complaint': '5411101937565214389',
        'block': '5411337207283749733',
    })
    FAMILY_EMOJI = config.get('family_emoji', {
        'married': '5222151792044843897',
        'nevermarried': '5222208107656028259',
        'havechildren': '5219822115884150876',
        'havenochildren': '5222151792044843897',
    })
    _deepseek_env = os.environ.get("DEEPSEEK_ENABLED")
    DEEPSEEK_ENABLED = (
        _deepseek_env.lower() in ("1", "true", "yes")
        if _deepseek_env is not None
        else bool(config.get('deepseek_enabled', False))
    )
    DEEPSEEK_URL = config.get('deepseek_url', 'https://chat.deepseek.com/')
    DEEPSEEK_PROFILE_DIR = config.get('deepseek_profile_dir', 'deepseek-profile')
    DEEPSEEK_TIMEOUT_SEC = int(config.get('deepseek_timeout_sec', 180))
    DEEPSEEK_POLL_SEC = int(config.get('deepseek_poll_sec', 15))
    DEEPSEEK_MAX_ATTEMPTS = int(config.get('deepseek_max_attempts', 3))
    FLOW_EMOJI = config.get('flow_emoji', {
        'continue': '5219873543822552796',
        'done': '5219918031093804250',
        'publish_open': '5219996328347611350',
        'publish_anonymous': '5219799605960551982',
        'publish_type': '5219946884684098154',
        'reset_confirm': '5219918031093804250',
        'reset_cancel': '5219820844573830099',
        'delete_confirm': '5220218773293805620',
        'delete_cancel': '5219820844573830099',
        'subscription': '5217430763993082249',
        'pay': '5219842345180115294',
        'pay_stars': '5219842345180115294',
        'invite': '5411350246804461567',
        'create_profile': '5413844214054166858',
    })
    LEGAL_LINKS = config.get('legal_links', {})
    LEGAL_TITLES = config.get('legal_titles', {})
    LEGAL_INTRO = config.get('legal_intro', '')
    LEGAL_ACCEPT_TEXT = config.get('legal_accept_text', 'Принимаю все условия')
    LEGAL_ACCEPT_EMOJI = config.get('legal_accept_emoji', '')
    ELASTIC_URL = config['elastic_url']
    ELASTIC_INDEX = config['elastic_index']
    
    DB_PATH = BASE_PATH+config['db_path']
    DATABASE_URL = os.environ.get("DATABASE_URL") or config.get(
        "database_url",
        "postgresql+psycopg://tgdating:tgdating@127.0.0.1:5432/tgdating",
    )
    
    DOWNLOADS_PATH = BASE_PATH+config['downloads_path']
    
except ValueError as e:
    raise ValueError(f"[config] Invalid config.json file format: {e}")
except Exception as e:
    raise Exception(f"[config] Error reading settings: {e}")
else:
    logger.info("[config] Reading settings completed")


def is_bot_owner(user_id: int) -> bool:
    """Владелец бота — ID из конфига (не админы из БД)."""
    if isinstance(LIST_ADMIN_USER_ID, (list, tuple, set)):
        return user_id in LIST_ADMIN_USER_ID
    return user_id == LIST_ADMIN_USER_ID
