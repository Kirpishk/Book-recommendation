from __future__ import annotations
import asyncio
import csv
import html
import importlib.util
import json
import logging
import os
import random
import re
import sqlite3
import sys
import tempfile
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, CallbackQuery, ErrorEvent, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, KeyboardButton, ReplyKeyboardMarkup
from dotenv import load_dotenv
from openpyxl import load_workbook
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
BASE = Path(__file__).resolve().parent
ENV_PATHS = list(dict.fromkeys([BASE / '.env', Path.cwd() / '.env']))
LOADED_ENV_PATHS: list[Path] = []
for env_path in ENV_PATHS:
    if env_path.is_file():
        load_dotenv(env_path, override=True, encoding='utf-8-sig')
        LOADED_ENV_PATHS.append(env_path)

def clean_secret(value: str | None) -> str:
    return (value or '').strip().strip('"').strip("'").strip()

def read_config_py_token() -> str:
    """Запасной вариант: можно создать config.py с BOT_TOKEN='...'."""
    config_path = BASE / 'config.py'
    if not config_path.is_file():
        return ''
    try:
        spec = importlib.util.spec_from_file_location('local_bot_config', config_path)
        if not spec or not spec.loader:
            return ''
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return clean_secret(getattr(module, 'BOT_TOKEN', '') or getattr(module, 'TOKEN', ''))
    except Exception as exc:
        print(f'Не удалось прочитать config.py: {exc}')
        return ''

def read_token() -> str:
    return clean_secret(os.getenv('BOT_TOKEN')) or read_config_py_token()

def save_token_to_env(token: str) -> None:
    """Сохраняет токен в .env рядом с bot.py, не трогая остальные настройки без нужды."""
    env_path = BASE / '.env'
    existing = env_path.read_text(encoding='utf-8-sig') if env_path.exists() else ''
    lines = [line for line in existing.splitlines() if not line.strip().startswith('BOT_TOKEN=')]
    lines.insert(0, f'BOT_TOKEN={token}')
    if not any((line.strip().startswith('ADMIN_IDS=') for line in lines)):
        lines.append('ADMIN_IDS=')
    if not any((line.strip().startswith('DB_PATH=') for line in lines)):
        lines.append('DB_PATH=bot.db')
    env_path.write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')

def ask_token_if_missing() -> str:
    token = read_token()
    if token:
        return token
    if not sys.stdin.isatty():
        return ''
    print('\nBOT_TOKEN не найден в .env, переменных окружения или config.py.')
    print(f'Папка bot.py: {BASE}')
    print('Проверенные .env:')
    for path in ENV_PATHS:
        print(f'- {path} | существует: {path.exists()}')
    token = clean_secret(input('8861397801:AAH_rNazz4dpQ-okrXxP5fLRKDt1-QFiQHI'
    ''))
    if token:
        save_token_to_env(token)
        os.environ['BOT_TOKEN'] = token
        print(f"Токен сохранён в {BASE / '.env'}")
    return token
DB_PATH = Path(os.getenv('DB_PATH', str(BASE / 'bot.db'))).expanduser()
if not DB_PATH.is_absolute():
    DB_PATH = BASE / DB_PATH
BOOKS_PATH = BASE / 'books.csv'
TOKEN = read_token()
INITIAL_ADMINS = {int(x.strip()) for x in os.getenv('ADMIN_IDS', '').split(',') if x.strip().isdigit()}
GENRES = {'classic': ('Классика', ('классика', 'классический')), 'fantasy': ('Фэнтези', ('фэнтези', 'сказка')), 'detective': ('Детектив', ('детектив', 'триллер', 'криминал')), 'romance': ('Любовь', ('любов', 'романтичес')), 'scifi': ('Фантастика', ('фантастика', 'научная фантастика', 'антиутопия')), 'adventure': ('Приключения', ('приключен', 'путешеств')), 'psychology': ('Психология', ('психолог', 'саморазвит')), 'business': ('Бизнес', ('бизнес', 'экономик', 'менеджмент', 'финанс'))}
MOODS = {'cheerful': ('Весёлое', ('юмор', 'сатира', 'приключен', 'сказка')), 'sad': ('Грустное', ('драма', 'трагедия', 'любов', 'психолог')), 'tense': ('Напряжённое', ('триллер', 'детектив', 'ужас', 'мистик')), 'thoughtful': ('Задумчивое', ('философ', 'классика', 'общество', 'антиутопия')), 'any': ('Любое', ())}
RATINGS = {'hits': 'Только хиты', 'new': 'Готов к открытиям', 'balanced': 'Баланс'}
VOLUMES = {'short': 'До 200 стр.', 'medium': '200–400 стр.', 'long': 'Больше 400', 'any': 'Неважно'}
GENRE_EMOJI = {'classic': '🏛', 'fantasy': '🐉', 'detective': '🕵️', 'romance': '💌', 'scifi': '🚀', 'adventure': '🧭', 'psychology': '🧠', 'business': '💼'}
MOOD_EMOJI = {'cheerful': '☀️', 'sad': '🌧', 'tense': '⚡', 'thoughtful': '🌙', 'any': '🎲'}
RATING_EMOJI = {'hits': '🏆', 'new': '🌱', 'balanced': '⚖️'}
VOLUME_EMOJI = {'short': '☕', 'medium': '📘', 'long': '📚', 'any': '🎯'}
MENU_TEXTS = {'start': '📚 Подобрать', 'again': '🔁 Ещё подборка', 'random': '🎲 Случайная', 'profile': '👤 Профиль', 'history': '📖 История', 'help': '❓ Помощь'}
SESSIONS: dict[int, dict[str, Any]] = {}
AWAIT_IMPORT: set[int] = set()
router = Router()
USER_COMMANDS = [
    BotCommand(command='start', description='Подобрать книги'),
    BotCommand(command='again', description='Ещё подборка'),
    BotCommand(command='profile', description='Профиль вкуса'),
    BotCommand(command='random', description='Случайная книга'),
    BotCommand(command='history', description='История'),
    BotCommand(command='grade', description='Оценить книгу'),
    BotCommand(command='help', description='Помощь')]
ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command='add_book', description='Добавить книгу'),
    BotCommand(command='update_book', description='Изменить книгу'),
    BotCommand(command='delete_book', description='Удалить книгу'),
    BotCommand(command='import', description='Импорт книг'),
    BotCommand(command='export', description='Экспорт книг'),
    BotCommand(command='stats', description='Статистика')]
HIDDEN_ADMIN_COMMANDS = '/create_admin, /drop_admin, /users, /logs'
SCHEMA = "\nPRAGMA journal_mode=WAL;\nCREATE TABLE IF NOT EXISTS books(\n id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, author TEXT NOT NULL,\n genre TEXT NOT NULL, pages INTEGER NOT NULL, source_rating REAL DEFAULT 0,\n description TEXT DEFAULT '', active INTEGER DEFAULT 1, UNIQUE(title,author));\nCREATE TABLE IF NOT EXISTS users(\n id INTEGER PRIMARY KEY, username TEXT, name TEXT, prefs TEXT DEFAULT '{}',\n last_seen TEXT NOT NULL);\nCREATE TABLE IF NOT EXISTS recommendations(\n id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, book_id INTEGER,\n score REAL, reason TEXT, created_at TEXT NOT NULL);\nCREATE TABLE IF NOT EXISTS user_books(\n user_id INTEGER, book_id INTEGER, grade INTEGER, read_at TEXT NOT NULL,\n PRIMARY KEY(user_id,book_id));\nCREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL);\nCREATE TABLE IF NOT EXISTS logs(\n id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT, traceback TEXT,\n user_id INTEGER, created_at TEXT NOT NULL);\n"

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db() -> None:
    with connect() as con:
        con.executescript(SCHEMA)
        con.executemany('INSERT OR IGNORE INTO admins VALUES(?,?)', [(uid, now()) for uid in INITIAL_ADMINS])
        count = con.execute('SELECT COUNT(*) FROM books').fetchone()[0]
    if not count and BOOKS_PATH.exists():
        import_rows(read_book_file(BOOKS_PATH), replace=False)

def touch_user(user: Any) -> None:
    if not user:
        return
    with connect() as con:
        con.execute('INSERT INTO users(id,username,name,last_seen) VALUES(?,?,?,?)\n            ON CONFLICT(id) DO UPDATE SET username=excluded.username,\n            name=excluded.name,last_seen=excluded.last_seen', (user.id, user.username, user.first_name, now()))

def is_admin(user_id: int) -> bool:
    with connect() as con:
        return con.execute('SELECT 1 FROM admins WHERE user_id=?', (user_id,)).fetchone() is not None

def save_prefs(user_id: int, prefs: dict[str, Any]) -> None:
    with connect() as con:
        con.execute('UPDATE users SET prefs=? WHERE id=?', (json.dumps(prefs, ensure_ascii=False), user_id))

def get_prefs(user_id: int) -> dict[str, Any]:
    with connect() as con:
        row = con.execute('SELECT prefs FROM users WHERE id=?', (user_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}

def book_rows(active_only: bool=True) -> list[dict[str, Any]]:
    where = 'WHERE b.active=1' if active_only else ''
    with connect() as con:
        rows = con.execute(f'SELECT b.*, COALESCE(AVG(u.grade),0) avg_rating, COUNT(u.grade) ratings\n            FROM books b LEFT JOIN user_books u ON u.book_id=b.id {where}\n            GROUP BY b.id ORDER BY b.id').fetchall()
    return [dict(r) for r in rows]

def get_book(book_id: int) -> dict[str, Any] | None:
    with connect() as con:
        row = con.execute('SELECT b.*,COALESCE(AVG(u.grade),0) avg_rating,COUNT(u.grade) ratings\n            FROM books b LEFT JOIN user_books u ON u.book_id=b.id\n            WHERE b.id=? GROUP BY b.id', (book_id,)).fetchone()
    return dict(row) if row else None

def clean_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    keys = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}
    try:
        title = str(keys.get('title') or keys.get('название') or '').strip()
        author = str(keys.get('author') or keys.get('автор') or '').strip()
        genre = str(keys.get('genre') or keys.get('жанр') or '').strip()
        pages = int(float(keys.get('pages') or keys.get('кол_страниц') or keys.get('страниц') or 0))
        rating = float(keys.get('source_rating') or keys.get('rating') or keys.get('рейтинг') or 0)
        description = str(keys.get('description') or keys.get('описание') or '').strip()
        if not title or not author or (not genre) or (pages <= 0):
            return None
        if not description:
            description = f'«{title}» — книга автора {author}. Жанры: {genre}. Объём: {pages} стр.'
        return dict(title=title, author=author, genre=genre, pages=pages, source_rating=max(0, min(rating, 5)), description=description)
    except (TypeError, ValueError):
        return None

def import_rows(rows: list[dict[str, Any]], replace: bool=True) -> dict[str, int]:
    result = {'added': 0, 'updated': 0, 'skipped': 0}
    with connect() as con:
        for raw in rows:
            item = clean_row(raw)
            if not item:
                result['skipped'] += 1
                continue
            old = con.execute('SELECT id FROM books WHERE lower(title)=lower(?) AND lower(author)=lower(?)', (item['title'], item['author'])).fetchone()
            if old and replace:
                con.execute('UPDATE books SET genre=?,pages=?,source_rating=?,description=?,active=1\n                    WHERE id=?', (item['genre'], item['pages'], item['source_rating'], item['description'], old[0]))
                result['updated'] += 1
            elif old:
                result['skipped'] += 1
            else:
                con.execute('INSERT INTO books(title,author,genre,pages,source_rating,description)\n                    VALUES(:title,:author,:genre,:pages,:source_rating,:description)', item)
                result['added'] += 1
    return result

def read_book_file(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))
    if suffix == '.json':
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, list) else data.get('books', [])
    if suffix == '.xlsx':
        sheet = load_workbook(path, read_only=True, data_only=True).active
        rows = list(sheet.iter_rows(values_only=True))
        headers = [str(v).strip() if v is not None else '' for v in rows[0]]
        return [dict(zip(headers, row)) for row in rows[1:] if any((v not in (None, '') for v in row))]
    raise ValueError('Поддерживаются CSV, JSON и XLSX')

def normalize(text: str) -> str:
    return re.sub('\\s+', ' ', (text or '').lower().replace('ё', 'е')).strip()

def volume_score(pages: int, kind: str) -> float:
    if kind == 'any':
        return 0.65
    if kind == 'short':
        return 1 if pages <= 200 else max(0, 1 - (pages - 200) / 500)
    if kind == 'medium':
        return 1 if 200 <= pages <= 400 else max(0, 1 - min(abs(pages - 200), abs(pages - 400)) / 400)
    return 1 if pages > 400 else pages / 400

def rating_score(book: dict[str, Any], kind: str) -> float:
    rating = book['avg_rating'] if book['ratings'] else book['source_rating']
    base = rating / 5 if rating else 0.5
    popularity = min(book['ratings'] / 10, 1)
    if kind == 'hits':
        return 0.8 * base + 0.2 * popularity
    if kind == 'new':
        return 0.7 + 0.3 * (1 - popularity)
    return 0.6 * base + 0.4 * (0.5 + popularity / 2)

def feedback_stats(user_id: int) -> dict[str, int]:
    with connect() as con:
        row = con.execute('SELECT COUNT(*) total,\n            SUM(CASE WHEN grade>=4 THEN 1 ELSE 0 END) liked,\n            SUM(CASE WHEN grade<=2 THEN 1 ELSE 0 END) disliked\n            FROM user_books WHERE user_id=? AND grade IS NOT NULL', (user_id,)).fetchone()
    return {'total': int(row['total'] or 0), 'liked': int(row['liked'] or 0), 'disliked': int(row['disliked'] or 0)}

def reason(book: dict[str, Any], prefs: dict[str, Any], learned: dict[str, float] | None=None) -> str:
    text = normalize(book['genre'] + ' ' + book['description'])
    parts = []
    learned = learned or {}
    if learned.get('has_liked') and learned.get('liked_similarity', 0) >= 0.08:
        parts.append('похожа на книги, которые вы оценили высоко')
    elif learned.get('has_disliked') and learned.get('disliked_similarity', 1) <= 0.05:
        parts.append('не похожа на книги, получившие от вас низкую оценку')
    for key in prefs.get('genres', []):
        if key in GENRES and any((x in text for x in GENRES[key][1])):
            parts.append(f'совпадает с жанром «{GENRES[key][0]}»')
            break
    mood = prefs.get('mood', 'any')
    if mood in MOODS and mood != 'any' and any((x in text for x in MOODS[mood][1])):
        parts.append(f'подходит под настроение «{MOODS[mood][0]}»')
    vol = prefs.get('volume', 'any')
    if vol == 'short' and book['pages'] <= 200 or (vol == 'medium' and 200 <= book['pages'] <= 400) or (vol == 'long' and book['pages'] > 400):
        parts.append('подходит по объёму')
    interests = [w for w in normalize(prefs.get('interests', '')).split() if len(w) > 3]
    found = next((w for w in interests if w in text), None)
    if found:
        parts.append(f'связана с интересом «{found}»')
    if parts:
        return '; '.join(parts[:3]).capitalize() + '.'
    return 'Лучше других совпадает с вашим обученным профилем.' if learned.get('count', 0) else 'Лучше других совпадает с совокупностью ваших предпочтений.'

def recommend(user_id: int, prefs: dict[str, Any], limit: int=3) -> list[dict[str, Any]]:
    books = book_rows()
    if not books:
        return []
    with connect() as con:
        excluded = {r[0] for r in con.execute('SELECT book_id FROM recommendations WHERE user_id=?\n            UNION SELECT book_id FROM user_books WHERE user_id=?', (user_id, user_id))}
        ratings = [(int(r[0]), int(r[1])) for r in con.execute('SELECT book_id,grade FROM user_books WHERE user_id=? AND grade IS NOT NULL', (user_id,))]
    candidates = [b for b in books if b['id'] not in excluded]
    if len(candidates) < limit:
        read_ids = {book_id for book_id, _ in ratings}
        with connect() as con:
            read_ids |= {r[0] for r in con.execute('SELECT book_id FROM user_books WHERE user_id=?', (user_id,))}
        candidates = [b for b in books if b['id'] not in read_ids]
    if not candidates:
        candidates = books
    expanded = [alias for key in prefs.get('genres', []) if key in GENRES for alias in GENRES[key][1]]
    mood_key = prefs.get('mood', 'any')
    mood_terms = MOODS.get(mood_key, MOODS['any'])[1]
    query = ' '.join(expanded + list(mood_terms) + [prefs.get('interests', '')]) or 'книга литература'
    docs = [f"{b['title']} {b['author']} {b['genre']} {b['genre']} {b['description']}" for b in books]
    matrix = TfidfVectorizer(ngram_range=(1, 2), token_pattern='(?u)\\b[\\w-]{2,}\\b').fit_transform(docs + [query])
    index_by_id = {b['id']: i for i, b in enumerate(books)}
    candidate_indexes = [index_by_id[b['id']] for b in candidates]
    explicit_vector = matrix[-1]
    profile_vector = explicit_vector.copy()
    positive_vector = explicit_vector * 0
    negative_vector = explicit_vector * 0
    positive_weight = negative_weight = 0.0
    for book_id, grade in ratings:
        idx = index_by_id.get(book_id)
        if idx is None or grade == 3:
            continue
        weight = abs((grade - 3) / 2)
        if grade > 3:
            positive_vector = positive_vector + matrix[idx] * weight
            positive_weight += weight
        else:
            negative_vector = negative_vector + matrix[idx] * weight
            negative_weight += weight
    if positive_weight:
        positive_vector = positive_vector * (1 / positive_weight)
    if negative_weight:
        negative_vector = negative_vector * (1 / negative_weight)
    signal_count = sum((grade != 3 for _, grade in ratings))
    learning_strength = min(signal_count / 6, 1.0)
    if positive_weight:
        profile_vector = profile_vector + positive_vector * (1.15 * learning_strength)
    if negative_weight:
        profile_vector = profile_vector - negative_vector * (0.9 * learning_strength)
    learned_semantic = cosine_similarity(profile_vector, matrix[candidate_indexes]).ravel()
    liked_similarity = cosine_similarity(positive_vector, matrix[candidate_indexes]).ravel() if positive_weight else [0.0] * len(candidates)
    disliked_similarity = cosine_similarity(negative_vector, matrix[candidate_indexes]).ravel() if negative_weight else [0.0] * len(candidates)
    scored = []
    for i, b in enumerate(candidates):
        text = normalize(b['genre'] + ' ' + b['description'])
        genres = [g for g in prefs.get('genres', []) if g in GENRES]
        overlap = sum((any((x in text for x in GENRES[g][1])) for g in genres)) / max(len(genres), 1)
        mood = 1 if mood_terms and any((x in text for x in mood_terms)) else 0.65 if not mood_terms else 0.4
        score = 0.58 * float(learned_semantic[i]) + 0.2 * overlap + 0.08 * mood + 0.08 * volume_score(b['pages'], prefs.get('volume', 'any')) + 0.06 * rating_score(b, prefs.get('rating', 'balanced'))
        learned = {'count': len(ratings), 'has_liked': bool(positive_weight), 'has_disliked': bool(negative_weight), 'liked_similarity': float(liked_similarity[i]), 'disliked_similarity': float(disliked_similarity[i])}
        scored.append((float(score), b, learned))
    scored.sort(key=lambda x: (-x[0], x[1]['title']))
    chosen, authors = ([], set())
    for score, book, learned in scored:
        if normalize(book['author']) in authors and len(scored) > limit:
            continue
        book = dict(book, score=score, reason=reason(book, prefs, learned))
        chosen.append(book)
        authors.add(normalize(book['author']))
        if len(chosen) == limit:
            break
    with connect() as con:
        con.executemany('INSERT INTO recommendations(user_id,book_id,score,reason,created_at) VALUES(?,?,?,?,?)', [(user_id, b['id'], b['score'], b['reason'], now()) for b in chosen])
    return chosen

def label_with_emoji(key: str, label: str, emoji_map: dict[str, str]) -> str:
    return f"{emoji_map.get(key, '•')} {label}"

def stars(value: float | int | None) -> str:
    if not value:
        return '☆☆☆☆☆'
    filled = max(0, min(5, round(float(value))))
    return '★' * filled + '☆' * (5 - filled)

def main_menu(user_id: int | None=None) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=MENU_TEXTS['start']), KeyboardButton(text=MENU_TEXTS['again'])], [KeyboardButton(text=MENU_TEXTS['random']), KeyboardButton(text=MENU_TEXTS['profile'])]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, input_field_placeholder='Выберите действие…')

def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✨ Начать красивую подборку', callback_data='survey:start')], [InlineKeyboardButton(text='🎲 Случайная книга', callback_data='ui:random'), InlineKeyboardButton(text='👤 Мой профиль', callback_data='ui:profile')]])

def after_recommendations_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔁 Ещё 3 книги', callback_data='ui:again')], [InlineKeyboardButton(text='🎲 Случайная', callback_data='ui:random'), InlineKeyboardButton(text='👤 Профиль', callback_data='ui:profile')]])

def buttons(options: dict[str, Any], prefix: str, cols: int=2) -> InlineKeyboardMarkup:
    maps = {'mood': MOOD_EMOJI, 'rating': RATING_EMOJI, 'volume': VOLUME_EMOJI}
    emoji_map = maps.get(prefix, {})
    items = []
    for k, v in options.items():
        label = v[0] if isinstance(v, tuple) else v
        items.append(InlineKeyboardButton(text=label_with_emoji(k, label, emoji_map), callback_data=f'{prefix}:{k}'))
    return InlineKeyboardMarkup(inline_keyboard=[items[i:i + cols] for i in range(0, len(items), cols)])

def genre_keyboard(selected: set[str]) -> InlineKeyboardMarkup:
    items = []
    for k, v in GENRES.items():
        mark = '✅' if k in selected else GENRE_EMOJI.get(k, '•')
        items.append(InlineKeyboardButton(text=f'{mark} {v[0]}', callback_data=f'genre:{k}'))
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    rows.append([InlineKeyboardButton(text='➡️ Дальше', callback_data='genre:done')])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def book_text(book: dict[str, Any], number: int | None=None) -> str:
    rating_value = book['avg_rating'] if book['ratings'] else book['source_rating']
    rating = f"{stars(rating_value)} {rating_value:.1f}/5 · {book['ratings']} оценок" if book['ratings'] else f'{stars(rating_value)} рейтинг источника: {rating_value:.1f}/5' if rating_value else '☆☆☆☆☆ пока нет оценок'
    prefix = f'<b>📕 Рекомендация #{number}</b>\n' if number else '<b>📕 Книжная находка</b>\n'
    score = f"\n🧬 <i>Совпадение: {book['score'] * 100:.0f}%</i>" if book.get('score') is not None else ''
    return f"{prefix}<b>{html.escape(book['title'])}</b>\n✍️ <i>{html.escape(book['author'])}</i>\n\n🏷 <b>Жанр:</b> {html.escape(book['genre'])}\n📄 <b>Объём:</b> {book['pages']} стр.\n⭐ <b>Оценка:</b> {rating}{score}\n\n📝 <b>О чём книга</b>\n{html.escape(book['description'])}" + (f"\n\n🎯 <b>Почему вам подходит</b>\n{html.escape(book['reason'])}" if book.get('reason') else '')

def book_actions(book_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✅ Уже прочитал', callback_data=f'read:{book_id}'), InlineKeyboardButton(text='⭐ Оценить', callback_data=f'pickgrade:{book_id}')], [InlineKeyboardButton(text='🔁 Ещё подборка', callback_data='ui:again')]])

class ActivityMiddleware(BaseMiddleware):

    async def __call__(self, handler, event, data):
        touch_user(getattr(event, 'from_user', None))
        return await handler(event, data)

async def begin_survey(message: Message, user_id: int) -> None:
    SESSIONS[user_id] = {'genres': set()}
    await message.answer('<b>🎛 Настроим ваш книжный вкус</b>\n\n<b>1/5. Любимые жанры</b>\nВыберите один или несколько вариантов. Потом нажмите «Дальше».\n\nМожно смешать, например: 🐉 фэнтези + 🕵️ детектив + 🚀 фантастика.', reply_markup=genre_keyboard(set()))

async def send_recommendations(message: Message, user_id: int, prefs: dict[str, Any]) -> None:
    found = recommend(user_id, prefs)
    if not found:
        await message.answer('📭 В каталоге пока нет подходящих книг.', reply_markup=main_menu(user_id))
        return
    stats = feedback_stats(user_id)
    intro = '<b>✨ Ваша персональная подборка готова</b>\n\nЯ учёл жанры, настроение, интересы, объём и ваши прошлые оценки.'
    if stats['total']:
        intro += f"\n🧠 Модель уже обучается на <b>{stats['total']}</b> ваших оценках."
    await message.answer(intro, reply_markup=main_menu(user_id))
    for i, book in enumerate(found, 1):
        await message.answer(book_text(book, i), reply_markup=book_actions(book['id']))
    await message.answer('Что делаем дальше?', reply_markup=after_recommendations_keyboard())

async def show_profile(message: Message, user_id: int) -> None:
    p = get_prefs(user_id)
    if not p:
        await message.answer('👤 Профиль ещё не заполнен. Сейчас быстро настроим вкус.', reply_markup=main_menu(user_id))
        await begin_survey(message, user_id)
        return
    genres = ', '.join((f"{GENRE_EMOJI.get(g, '•')} {GENRES[g][0]}" for g in p.get('genres', []) if g in GENRES)) or 'не выбраны'
    stats = feedback_stats(user_id)
    learning = f"🧠 обучена на <b>{stats['total']}</b> оценках · 👍 {stats['liked']} · 👎 {stats['disliked']}" if stats['total'] else '🧠 ждёт первые оценки'
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✏️ Изменить предпочтения', callback_data='survey:start')], [InlineKeyboardButton(text='🔁 Подобрать книги', callback_data='ui:again'), InlineKeyboardButton(text='🎲 Случайная', callback_data='ui:random')]])
    await message.answer(f"<b>👤 Ваш книжный профиль</b>\n\n<b>Жанры:</b> {html.escape(genres)}\n<b>Настроение:</b> {MOOD_EMOJI.get(p['mood'], '•')} {MOODS[p['mood']][0]}\n<b>Рейтинг:</b> {RATING_EMOJI.get(p['rating'], '•')} {RATINGS[p['rating']]}\n<b>Объём:</b> {VOLUME_EMOJI.get(p['volume'], '•')} {VOLUMES[p['volume']]}\n<b>Интересы:</b> {html.escape(p.get('interests') or 'не указаны')}\n\n{learning}", reply_markup=kb)

async def send_random_book(message: Message, user_id: int) -> None:
    books = book_rows()
    if not books:
        await message.answer('📭 Каталог пуст.', reply_markup=main_menu(user_id))
        return
    book = random.choice(books)
    await message.answer('<b>🎲 Случайная рекомендация</b>', reply_markup=main_menu(user_id))
    await message.answer(book_text(book), reply_markup=book_actions(book['id']))

async def send_history(message: Message, user_id: int) -> None:
    with connect() as con:
        rows = con.execute('SELECT b.title,b.author,u.grade,u.read_at FROM user_books u\n        JOIN books b ON b.id=u.book_id WHERE u.user_id=? ORDER BY u.read_at DESC LIMIT 30', (user_id,)).fetchall()
    if not rows:
        await message.answer('📖 История пока пуста. Нажмите «прочитал» у книги или поставьте оценку.', reply_markup=main_menu(user_id))
        return
    lines = ['<b>📖 Ваша книжная история</b>', '']
    for r in rows:
        grade = f" · ⭐ {r['grade']}/5" if r['grade'] else ''
        lines.append(f"• <b>{html.escape(r['title'])}</b> — {html.escape(r['author'])}{grade}")
    await message.answer('\n'.join(lines)[:4000], reply_markup=main_menu(user_id))

@router.message(CommandStart())
async def start(message: Message):
    await message.answer('<b>📚 Любой книжкаш</b>\n<i>Подберу книги под настроение, вкус и ваши оценки.</i>\n\n✨ Пройдите короткий опрос — и получите 3 рекомендации с объяснением.\n🧠 После оценок бот начинает самообучаться: любимое усиливает, нелюбимое отсекает.', reply_markup=main_menu(message.from_user.id))
    await message.answer('Готовы выбрать новую книгу?', reply_markup=home_keyboard())

@router.message(Command('help'))
async def help_command(message: Message):
    text = '<b>🧭 Главное</b>\n\n📚 /start — настроить вкус и получить книги\n🔁 /again — новая подборка без опроса\n👤 /profile — профиль и обучение модели\n🎲 /random — быстрая случайная книга\n📖 /history — прочитанные и оценённые книги\n⭐ /grade — оценить последнюю рекомендацию\n\n<b>Как я обучаюсь</b>\n⭐ 4–5 усиливают похожие книги, 1–2 уменьшают их шанс, 3 остаётся нейтральной.'
    if is_admin(message.from_user.id):
        text += '\n\n<b>Админ, частые команды</b>\n/add_book, /update_book, /delete_book, /import, /export, /stats\n\n<b>Служебные команды</b>\n' + HIDDEN_ADMIN_COMMANDS
    await message.answer(text, reply_markup=main_menu(message.from_user.id))

@router.callback_query(F.data.startswith('ui:'))
async def ui_actions(callback: CallbackQuery):
    action = callback.data.split(':', 1)[1]
    uid = callback.from_user.id
    await callback.answer()
    if action == 'again':
        prefs = get_prefs(uid)
        await send_recommendations(callback.message, uid, prefs) if prefs else await begin_survey(callback.message, uid)
    elif action == 'random':
        await send_random_book(callback.message, uid)
    elif action == 'profile':
        await show_profile(callback.message, uid)
    elif action == 'history':
        await send_history(callback.message, uid)
    elif action == 'help':
        await callback.message.answer('Нажмите /help или выберите действие в меню.', reply_markup=main_menu(uid))

@router.callback_query(F.data == 'survey:start')
async def survey_start(callback: CallbackQuery):
    await callback.answer()
    await begin_survey(callback.message, callback.from_user.id)

@router.callback_query(F.data.startswith('genre:'))
async def genre_step(callback: CallbackQuery):
    uid, value = (callback.from_user.id, callback.data.split(':', 1)[1])
    session = SESSIONS.setdefault(uid, {'genres': set()})
    if value != 'done':
        selected = session['genres']
        selected.remove(value) if value in selected else selected.add(value)
        await callback.message.edit_reply_markup(reply_markup=genre_keyboard(selected))
    elif not session['genres']:
        await callback.answer('Выберите хотя бы один жанр', show_alert=True)
        return
    else:
        await callback.message.answer('<b>2/5. Какое настроение ищем?</b>\nВыберите атмосферу, в которой хочется провести вечер.', reply_markup=buttons(MOODS, 'mood'))
    await callback.answer()

@router.callback_query(F.data.startswith('mood:'))
async def mood_step(callback: CallbackQuery):
    SESSIONS.setdefault(callback.from_user.id, {})['mood'] = callback.data.split(':')[1]
    await callback.answer()
    await callback.message.answer('<b>3/5. Как относимся к рейтингу?</b>\nМожно выбрать проверенные хиты или оставить место открытиям.', reply_markup=buttons(RATINGS, 'rating', 1))

@router.callback_query(F.data.startswith('rating:'))
async def rating_step(callback: CallbackQuery):
    SESSIONS.setdefault(callback.from_user.id, {})['rating'] = callback.data.split(':')[1]
    await callback.answer()
    await callback.message.answer('<b>4/5. Какой объём комфортен?</b>\nКороткая книга на вечер или большой роман надолго?', reply_markup=buttons(VOLUMES, 'volume'))

@router.callback_query(F.data.startswith('volume:'))
async def volume_step(callback: CallbackQuery):
    session = SESSIONS.setdefault(callback.from_user.id, {})
    session['volume'] = callback.data.split(':')[1]
    session['waiting_interest'] = True
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='⏭ Пропустить', callback_data='interest:skip')]])
    await callback.answer()
    await callback.message.answer('<b>5/5. Какие темы цепляют?</b>\nНапишите через запятую: космос, история, отношения, бизнес.\n\nЧем точнее темы, тем умнее подборка.', reply_markup=kb)

async def finish_survey(message: Message, user_id: int, interests: str):
    data = SESSIONS.pop(user_id, {})
    prefs = {'genres': sorted(data.get('genres', [])), 'mood': data.get('mood', 'any'), 'rating': data.get('rating', 'balanced'), 'volume': data.get('volume', 'any'), 'interests': interests.strip()}
    save_prefs(user_id, prefs)
    await send_recommendations(message, user_id, prefs)

@router.callback_query(F.data == 'interest:skip')
async def skip_interest(callback: CallbackQuery):
    await callback.answer()
    await finish_survey(callback.message, callback.from_user.id, '')

@router.message(Command('again'))
async def again(message: Message):
    prefs = get_prefs(message.from_user.id)
    await send_recommendations(message, message.from_user.id, prefs) if prefs else await begin_survey(message, message.from_user.id)

@router.message(Command('profile'))
async def profile(message: Message):
    await show_profile(message, message.from_user.id)

@router.message(Command('random'))
async def random_command(message: Message):
    await send_random_book(message, message.from_user.id)

@router.callback_query(F.data.startswith('read:'))
async def mark_read(callback: CallbackQuery):
    book_id = int(callback.data.split(':')[1])
    with connect() as con:
        con.execute('INSERT OR IGNORE INTO user_books(user_id,book_id,read_at) VALUES(?,?,?)', (callback.from_user.id, book_id, now()))
    await callback.answer('Книга добавлена в историю 📖')

@router.callback_query(F.data.startswith('pickgrade:'))
async def pick_grade(callback: CallbackQuery):
    book_id = callback.data.split(':')[1]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='⭐' * n, callback_data=f'setgrade:{book_id}:{n}') for n in range(1, 6)]])
    await callback.answer()
    await callback.message.answer('<b>⭐ Ваша оценка</b>\nВыберите, насколько книга вам зашла:', reply_markup=kb)

@router.callback_query(F.data.startswith('setgrade:'))
async def set_grade(callback: CallbackQuery):
    _, book_id, grade = callback.data.split(':')
    with connect() as con:
        con.execute('INSERT INTO user_books(user_id,book_id,grade,read_at) VALUES(?,?,?,?)\n        ON CONFLICT(user_id,book_id) DO UPDATE SET grade=excluded.grade', (callback.from_user.id, int(book_id), int(grade), now()))
    stats = feedback_stats(callback.from_user.id)
    await callback.answer(f'Оценка {grade}/5 сохранена')
    await callback.message.edit_text(f"⭐ Оценка <b>{grade}/5</b> сохранена.\n🧠 Модель обновлена на основе <b>{stats['total']}</b> оценок.\n\nНажмите 🔁 /again — и я уже учту новый вкус.")

@router.message(Command('grade'))
async def grade_command(message: Message):
    with connect() as con:
        rows = con.execute('SELECT DISTINCT b.id,b.title FROM books b JOIN recommendations r ON r.book_id=b.id\n        WHERE r.user_id=? ORDER BY r.id DESC LIMIT 10', (message.from_user.id,)).fetchall()
    if not rows:
        await message.answer('Сначала получите рекомендации.')
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=r['title'][:45], callback_data=f"pickgrade:{r['id']}")] for r in rows])
    await message.answer('Какую книгу оценить?', reply_markup=kb)

@router.message(Command('history'))
async def history(message: Message):
    await send_history(message, message.from_user.id)

def command_arg(message: Message) -> str:
    return (message.text or '').partition(' ')[2].strip()

async def deny_unless_admin(message: Message) -> bool:
    if is_admin(message.from_user.id):
        return False
    await message.answer('Команда доступна только администратору.')
    return True

@router.message(Command('add_book'))
async def add_book(message: Message):
    if await deny_unless_admin(message):
        return
    parts = [x.strip() for x in command_arg(message).split('|')]
    if len(parts) != 6:
        await message.answer('Формат: /add_book название | автор | жанр | страницы | рейтинг | описание')
        return
    item = clean_row(dict(zip(('title', 'author', 'genre', 'pages', 'source_rating', 'description'), parts)))
    if not item:
        await message.answer('Проверьте поля, страницы и рейтинг.')
        return
    result = import_rows([item], replace=False)
    await message.answer('✅ Книга добавлена.' if result['added'] else 'ℹ️ Такая книга уже есть.')

@router.message(Command('delete_book'))
async def delete_book(message: Message):
    if await deny_unless_admin(message):
        return
    try:
        book_id = int(command_arg(message))
    except ValueError:
        await message.answer('Формат: /delete_book ID')
        return
    with connect() as con:
        changed = con.execute('UPDATE books SET active=0 WHERE id=? AND active=1', (book_id,)).rowcount
    await message.answer('🗑 Книга удалена из каталога.' if changed else '🔎 Книга не найдена.')

@router.message(Command('update_book'))
async def update_book(message: Message):
    if await deny_unless_admin(message):
        return
    parts = [x.strip() for x in command_arg(message).split('|', 2)]
    allowed = {'title', 'author', 'genre', 'pages', 'source_rating', 'description', 'active'}
    if len(parts) != 3 or parts[1] not in allowed:
        await message.answer('Формат: /update_book ID | поле | значение\nПоля: ' + ', '.join(sorted(allowed)))
        return
    try:
        book_id, field, value = (int(parts[0]), parts[1], parts[2])
        value = int(value) if field in {'pages', 'active'} else float(value.replace(',', '.')) if field == 'source_rating' else value
        with connect() as con:
            changed = con.execute(f'UPDATE books SET {field}=? WHERE id=?', (value, book_id)).rowcount
        await message.answer('✅ Изменение сохранено.' if changed else '🔎 Книга не найдена.')
    except (ValueError, sqlite3.Error) as exc:
        await message.answer('Не удалось обновить книгу: ' + html.escape(str(exc)[:200]))

@router.message(Command('create_admin'))
async def create_admin(message: Message):
    if await deny_unless_admin(message):
        return
    try:
        uid = int(command_arg(message))
    except ValueError:
        await message.answer('Формат: /create_admin TELEGRAM_ID')
        return
    with connect() as con:
        con.execute('INSERT OR IGNORE INTO admins VALUES(?,?)', (uid, now()))
    await message.bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=uid))
    await message.answer('Администратор добавлен.')

@router.message(Command('drop_admin'))
async def drop_admin(message: Message):
    if await deny_unless_admin(message):
        return
    try:
        uid = int(command_arg(message))
    except ValueError:
        await message.answer('Формат: /drop_admin TELEGRAM_ID')
        return
    if uid == message.from_user.id:
        await message.answer('Нельзя удалить собственные права.')
        return
    with connect() as con:
        if con.execute('SELECT COUNT(*) FROM admins').fetchone()[0] <= 1:
            await message.answer('Нельзя удалить последнего администратора.')
            return
        changed = con.execute('DELETE FROM admins WHERE user_id=?', (uid,)).rowcount
    await message.bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeChat(chat_id=uid))
    await message.answer('Права удалены.' if changed else 'Администратор не найден.')

@router.message(Command('stats'))
async def stats(message: Message):
    if await deny_unless_admin(message):
        return
    week, month = ((datetime.now(timezone.utc) - timedelta(days=n)).isoformat() for n in (7, 30))
    with connect() as con:
        values = {'users': con.execute('SELECT COUNT(*) FROM users').fetchone()[0], 'week': con.execute('SELECT COUNT(*) FROM users WHERE last_seen>=?', (week,)).fetchone()[0], 'month': con.execute('SELECT COUNT(*) FROM users WHERE last_seen>=?', (month,)).fetchone()[0], 'books': con.execute('SELECT COUNT(*) FROM books WHERE active=1').fetchone()[0], 'recs': con.execute('SELECT COUNT(*) FROM recommendations').fetchone()[0], 'grades': con.execute('SELECT COUNT(*) FROM user_books WHERE grade IS NOT NULL').fetchone()[0], 'avg': con.execute('SELECT COALESCE(AVG(grade),0) FROM user_books').fetchone()[0]}
    await message.answer(f"<b>Статистика</b>\nПользователи: {values['users']}\nАктивны 7/30 дней: {values['week']}/{values['month']}\nКниги: {values['books']}\nРекомендации: {values['recs']}\nОценки: {values['grades']}\nСредняя: {values['avg']:.2f}/5")

@router.message(Command('export'))
async def export_books(message: Message):
    if await deny_unless_admin(message):
        return
    fmt = 'json' if command_arg(message).lower() == 'json' else 'csv'
    rows = book_rows(active_only=False)
    fields = ['id', 'title', 'author', 'genre', 'pages', 'source_rating', 'description', 'active']
    with tempfile.NamedTemporaryFile(delete=False, suffix=f'.{fmt}', mode='w', encoding='utf-8-sig', newline='') as f:
        path = Path(f.name)
        if fmt == 'json':
            json.dump([{k: r[k] for k in fields} for r in rows], f, ensure_ascii=False, indent=2)
        else:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(({k: r[k] for k in fields} for r in rows))
    try:
        await message.answer_document(FSInputFile(path), caption=f'Книг: {len(rows)}')
    finally:
        path.unlink(missing_ok=True)

@router.message(Command('import'))
async def import_start(message: Message):
    if await deny_unless_admin(message):
        return
    AWAIT_IMPORT.add(message.from_user.id)
    await message.answer('Отправьте CSV, JSON или XLSX. Совпадения будут обновлены.')

@router.message(F.document)
async def import_file(message: Message):
    uid = message.from_user.id
    if uid not in AWAIT_IMPORT or not is_admin(uid):
        return
    suffix = Path(message.document.file_name or '').suffix.lower()
    if suffix not in {'.csv', '.json', '.xlsx'}:
        await message.answer('Нужен CSV, JSON или XLSX.')
        return
    temp = Path(tempfile.gettempdir()) / f'books_{uid}_{message.message_id}{suffix}'
    try:
        await message.bot.download(message.document, destination=temp)
        result = import_rows(read_book_file(temp), replace=True)
        await message.answer(f"Импорт завершён. Добавлено: {result['added']}, обновлено: {result['updated']}, пропущено: {result['skipped']}.")
    except Exception as exc:
        await message.answer('Ошибка импорта: ' + html.escape(str(exc)[:400]))
    finally:
        temp.unlink(missing_ok=True)
        AWAIT_IMPORT.discard(uid)

@router.message(Command('users'))
async def users(message: Message):
    if await deny_unless_admin(message):
        return
    with connect() as con:
        rows = con.execute('SELECT * FROM users ORDER BY last_seen DESC LIMIT 50').fetchall()
    lines = ['<b>Активные пользователи</b>'] + [f"<code>{r['id']}</code> — {html.escape(r['name'] or 'Без имени')}" + (f" (@{html.escape(r['username'])})" if r['username'] else '') + f", {r['last_seen'][:16]}" for r in rows]
    await message.answer('\n'.join(lines)[:4000])

@router.message(Command('logs'))
async def logs(message: Message):
    if await deny_unless_admin(message):
        return
    with connect() as con:
        rows = con.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 15').fetchall()
    if not rows:
        await message.answer('Журнал ошибок пуст.')
        return
    await message.answer('\n\n'.join((f"#{r['id']} {r['created_at']} user={r['user_id']}\n{html.escape(r['message'][:250])}" for r in rows))[:4000])

@router.message(F.text)
async def text_input(message: Message):
    uid = message.from_user.id
    text = (message.text or '').strip()
    session = SESSIONS.get(uid)
    if session and session.get('waiting_interest') and (not text.startswith('/')):
        await finish_survey(message, uid, text)
        return
    if text == MENU_TEXTS['start']:
        await begin_survey(message, uid)
    elif text == MENU_TEXTS['again']:
        prefs = get_prefs(uid)
        await send_recommendations(message, uid, prefs) if prefs else await begin_survey(message, uid)
    elif text == MENU_TEXTS['random']:
        await send_random_book(message, uid)
    elif text == MENU_TEXTS['profile']:
        await show_profile(message, uid)
    elif text == MENU_TEXTS['history']:
        await send_history(message, uid)
    elif text == MENU_TEXTS['help']:
        await help_command(message)

@router.error()
async def errors(event: ErrorEvent):
    exc = event.exception
    update = event.update
    user_id = None
    if update.message and update.message.from_user:
        user_id = update.message.from_user.id
    elif update.callback_query and update.callback_query.from_user:
        user_id = update.callback_query.from_user.id
    trace = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    logging.error('Ошибка update', exc_info=(type(exc), exc, exc.__traceback__))
    with connect() as con:
        con.execute('INSERT INTO logs(message,traceback,user_id,created_at) VALUES(?,?,?,?)', (str(exc), trace, user_id, now()))
    if update.message:
        try:
            await update.message.answer('Произошла ошибка. Она записана в журнал.')
        except Exception:
            pass
    return True

async def main():
    global TOKEN
    TOKEN = TOKEN or ask_token_if_missing()
    if not TOKEN:
        checked = '\n'.join((f'- {path} | существует: {path.exists()}' for path in ENV_PATHS))
        config_path = BASE / 'config.py'
        folder_items = ', '.join(sorted((p.name for p in BASE.iterdir()))[:40])
        raise RuntimeError(f"BOT_TOKEN не найден.\nПапка bot.py: {BASE}\nПроверены .env:\n{checked}\nconfig.py: {config_path} | существует: {config_path.exists()}\nФайлы в папке: {folder_items}\n\nРешение без .env: создайте рядом с bot.py файл config.py со строкой:\nBOT_TOKEN = 'ваш_новый_токен'")
    loaded = ', '.join((str(p) for p in LOADED_ENV_PATHS)) or 'переменные окружения/config.py/ручной ввод'
    logging.info('Настройки загружены из %s', loaded)
    init_db()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.message.outer_middleware(ActivityMiddleware())
    dp.callback_query.outer_middleware(ActivityMiddleware())
    dp.include_router(router)
    await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
    with connect() as con:
        admin_ids = [r[0] for r in con.execute('SELECT user_id FROM admins')]
    for uid in admin_ids:
        try:
            await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=uid))
        except Exception:
            logging.warning('Не удалось назначить команды админу %s', uid)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)s | %(message)s')
    asyncio.run(main())
