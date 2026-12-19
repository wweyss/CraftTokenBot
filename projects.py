"""«Проекты»: группировка чатов и работ (фото, видео, аудио) пользователя. Проект — только метка: цены, резервы и списания от него не зависят.
Владелец проверяется в каждом запросе; project_id у чужого/несуществующего проекта никогда не записывается."""
import base64
import re
import uuid
from datetime import datetime, timezone

from database import query

TITLE_MAX, ICON_MAX, DESC_MAX, LIMIT, ASSIGN_MAX = 60, 8, 300, 30, 100
KINDS = ("chat", "image", "video", "audio")
PROJECT_ID = re.compile(r"[0-9]{1,18}")


class ProjectError(ValueError):
    pass


def clean(data):
    """-> (title, icon, description) or ProjectError. Limits are enforced here, not in the browser."""
    if not isinstance(data, dict):
        raise ProjectError("Некорректные данные проекта.")
    out = []
    for key, limit, required, label in (("title", TITLE_MAX, True, "Название"), ("icon", ICON_MAX, False, "Иконка"), ("description", DESC_MAX, False, "Описание")):
        value = data.get(key, "")
        if not isinstance(value, str):
            raise ProjectError("Некорректные данные проекта.")
        value = value.strip()
        if required and not value:
            raise ProjectError(f"{label}: заполните поле.")
        if len(value) > limit:
            raise ProjectError(f"{label}: не длиннее {limit} символов.")
        out.append(value)
    return tuple(out)


def parse_assign(data):
    """-> (kind 'dialog'|'job', ids, project_id int | None). project_id null/0 = убрать из проекта."""
    if not isinstance(data, dict) or data.get("kind") not in ("dialog", "job"):
        raise ProjectError("Некорректный запрос.")
    ids, kind = data.get("ids"), data["kind"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= ASSIGN_MAX:
        raise ProjectError(f"Укажите от 1 до {ASSIGN_MAX} элементов.")
    clean_ids = []
    for raw in ids:
        if kind == "dialog":
            if isinstance(raw, bool) or not isinstance(raw, (int, str)) or not re.fullmatch(r"[0-9]{1,18}", str(raw)):
                raise ProjectError("Некорректный идентификатор.")
            clean_ids.append(int(raw))
        else:
            try:
                clean_ids.append(str(uuid.UUID(str(raw))))
            except (ValueError, AttributeError):
                raise ProjectError("Некорректный идентификатор.")
    pid = data.get("project_id")
    if pid in (None, 0, "0", ""):
        pid = None
    elif isinstance(pid, bool) or not isinstance(pid, (int, str)) or not PROJECT_ID.fullmatch(str(pid)):
        raise ProjectError("Некорректный проект.")
    else:
        pid = int(pid)
    return kind, list(dict.fromkeys(clean_ids)), pid


def encode_cursor(ts, key):
    return base64.urlsafe_b64encode(f"{ts.isoformat()}|{key}".encode()).decode().rstrip("=")


def decode_cursor(raw):
    try:
        stamp, key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode().split("|", 1)
        datetime.fromisoformat(stamp)
        if not re.fullmatch(r"(chat:[0-9]{1,18}|job:[0-9a-f-]{36})", key):
            return None
        return stamp, key
    except (ValueError, UnicodeError):
        return None


def _cursor_ts(stamp):
    dt = datetime.fromisoformat(stamp)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def public(row):
    out = {"id": str(row["id"]), "title": row["title"], "icon": row["icon"], "description": row["description"],
           "created_at": row["created_at"].isoformat(), "updated_at": row["updated_at"].isoformat()}
    if "chats" in row:
        out["counts"] = {"chat": row["chats"], "image": row["images"], "video": row["videos"], "audio": row["audios"]}
    return out


class ProjectStore:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _slots(*kinds):
        import models_catalog as mc
        return [k for k, spec in mc.ALL.items() if spec.kind in kinds]

    async def list(self, user_id):
        slots = {"i": self._slots("image"), "v": self._slots("video"), "a": self._slots("music", "voice")}
        async with self.db.engine.connect() as conn:
            rows = (await query(conn, """
                SELECT p.id, p.title, p.icon, p.description, p.created_at, p.updated_at,
                  (SELECT COUNT(*) FROM dialogs d WHERE d.project_id=p.id AND d.user_id=:u AND d.hidden_at IS NULL
                     AND EXISTS (SELECT 1 FROM messages m WHERE m.dialog_id=d.id)) AS chats,
                  (SELECT COUNT(*) FROM generation_jobs j WHERE j.project_id=p.id AND j.user_id=:u AND j.hidden_at IS NULL AND j.status='succeeded'
                     AND (j.action='photo_edit' OR (j.action='generate' AND j.model_slot = ANY(CAST(:si AS TEXT[]))))) AS images,
                  (SELECT COUNT(*) FROM generation_jobs j WHERE j.project_id=p.id AND j.user_id=:u AND j.hidden_at IS NULL AND j.status='succeeded'
                     AND j.action='generate' AND j.model_slot = ANY(CAST(:sv AS TEXT[]))) AS videos,
                  (SELECT COUNT(*) FROM generation_jobs j WHERE j.project_id=p.id AND j.user_id=:u AND j.hidden_at IS NULL AND j.status='succeeded'
                     AND j.action='generate' AND j.model_slot = ANY(CAST(:sa AS TEXT[]))) AS audios
                FROM projects p WHERE p.user_id=:u ORDER BY p.updated_at DESC, p.id DESC
            """, u=user_id, si=slots["i"], sv=slots["v"], sa=slots["a"])).mappings().all()
        return [dict(r) for r in rows]

    async def get(self, user_id, project_id):
        async with self.db.engine.connect() as conn:
            r = (await query(conn, "SELECT id, title, icon, description, created_at, updated_at FROM projects WHERE id=:p AND user_id=:u",
                             p=project_id, u=user_id)).mappings().one_or_none()
        return dict(r) if r else None

    async def save(self, user_id, project_id, title, icon, description):
        """Create (project_id None) or edit an own project. -> row | 'limit' | None (foreign / missing)."""
        async with self.db.engine.begin() as conn:
            if project_id is None:
                await query(conn, "SELECT user_id FROM users WHERE user_id=:u FOR UPDATE", u=user_id)
                if (await query(conn, "SELECT COUNT(*) FROM projects WHERE user_id=:u", u=user_id)).scalar_one() >= LIMIT:
                    return "limit"
                row = (await query(conn, "INSERT INTO projects(user_id,title,icon,description) VALUES (:u,:t,:i,:d) "
                                         "RETURNING id, title, icon, description, created_at, updated_at", u=user_id, t=title, i=icon, d=description)).mappings().one()
            else:
                row = (await query(conn, "UPDATE projects SET title=:t, icon=:i, description=:d, updated_at=now() WHERE id=:p AND user_id=:u "
                                         "RETURNING id, title, icon, description, created_at, updated_at", p=project_id, u=user_id, t=title, i=icon, d=description)).mappings().one_or_none()
                if row is None:
                    return None
        return dict(row)

    async def delete(self, user_id, project_id):
        """Removes only the project; the FK (ON DELETE SET NULL) detaches its chats and works, nothing else is touched."""
        async with self.db.engine.begin() as conn:
            return (await query(conn, "DELETE FROM projects WHERE id=:p AND user_id=:u RETURNING id", p=project_id, u=user_id)).scalar_one_or_none() is not None

    async def assign(self, user_id, kind, ids, project_id):
        """Move own dialogs / jobs into an own project (project_id None = remove). -> number moved, or None for a foreign / missing project.
        Only project_id changes: no updated_at, ledger, wallet or status is touched."""
        async with self.db.engine.begin() as conn:
            if project_id is not None:
                if (await query(conn, "SELECT 1 FROM projects WHERE id=:p AND user_id=:u FOR SHARE", p=project_id, u=user_id)).first() is None:
                    return None
            if kind == "dialog":
                sql = "UPDATE dialogs SET project_id=:p WHERE user_id=:u AND id = ANY(CAST(:ids AS BIGINT[])) AND project_id IS DISTINCT FROM :p"
            else:
                sql = "UPDATE generation_jobs SET project_id=:p WHERE user_id=:u AND id = ANY(CAST(:ids AS UUID[])) AND project_id IS DISTINCT FROM :p"
            moved = (await query(conn, sql, p=project_id, u=user_id, ids=ids)).rowcount
            if moved and project_id is not None:
                await query(conn, "UPDATE projects SET updated_at=now() WHERE id=:p", p=project_id)
        return moved

    async def feed(self, user_id, project_id, limit=20, cursor=None, kind=None):
        """Chats + finished works of an own project, newest first. -> (items, more) | None for a foreign project.
        Items are {kind, ts, key, ...}: chats carry id/title/total, works carry the generation row (render with public_job)."""
        limit = max(1, min(int(limit), 50))
        if kind is not None and kind not in KINDS:
            raise ValueError("unknown project kind")
        if await self.get(user_id, project_id) is None:
            return None
        items = []
        async with self.db.engine.connect() as conn:
            secs = await self.db._retention_secs(conn, user_id)
            if kind in (None, "chat"):
                where, params = "", {"u": user_id, "p": project_id, "lim": limit + 1, "secs": secs}
                if cursor:
                    where = "AND (t.ts, ('chat:' || CAST(t.id AS TEXT)) COLLATE \"C\") < (CAST(:c AS TIMESTAMPTZ), CAST(:k AS TEXT) COLLATE \"C\")"
                    params.update(c=_cursor_ts(cursor[0]), k=cursor[1])
                rows = (await query(conn, f"""
                    SELECT * FROM (
                      SELECT d.id, d.created_at,
                        COALESCE((SELECT MAX(m.created_at) FROM messages m WHERE m.dialog_id=d.id), d.created_at) AS ts,
                        (SELECT m.content FROM messages m WHERE m.dialog_id=d.id AND m.role='user' ORDER BY m.id LIMIT 1) AS first_prompt,
                        (SELECT COUNT(*) FROM messages m WHERE m.dialog_id=d.id) AS total
                      FROM dialogs d WHERE d.user_id=:u AND d.project_id=:p AND d.hidden_at IS NULL
                        AND EXISTS (SELECT 1 FROM messages m WHERE m.dialog_id=d.id)) t
                    WHERE t.ts > now() - make_interval(secs => :secs) {where}
                    ORDER BY t.ts DESC, ('chat:' || CAST(t.id AS TEXT)) COLLATE \"C\" DESC LIMIT :lim""", **params)).mappings().all()
                items += [{"kind": "chat", "ts": r["ts"], "key": f"chat:{r['id']}", "id": str(r["id"]), "title": (r["first_prompt"] or "")[:120], "total": r["total"]} for r in rows]
            if kind != "chat":
                import models_catalog as mc
                where, params = "", {"u": user_id, "p": project_id, "lim": limit + 1, "secs": secs}
                if kind == "image":
                    where, params["slots"] = " AND (action='photo_edit' OR (action='generate' AND model_slot = ANY(CAST(:slots AS TEXT[]))))", self._slots("image")
                elif kind in ("video", "audio"):
                    where, params["slots"] = " AND action='generate' AND model_slot = ANY(CAST(:slots AS TEXT[]))", self._slots("video") if kind == "video" else self._slots("music", "voice")
                else:
                    where, params["slots"] = " AND (action='photo_edit' OR (action='generate' AND model_slot = ANY(CAST(:slots AS TEXT[]))))", self._slots("image", "video", "music", "voice")
                if cursor:
                    where += " AND (created_at, ('job:' || CAST(id AS TEXT)) COLLATE \"C\") < (CAST(:c AS TIMESTAMPTZ), CAST(:k AS TEXT) COLLATE \"C\")"
                    params.update(c=_cursor_ts(cursor[0]), k=cursor[1])
                rows = (await query(conn, f"SELECT {self.db.HISTORY_COLUMNS} FROM generation_jobs WHERE user_id=:u AND project_id=:p AND hidden_at IS NULL "
                                          f"AND status='succeeded' AND created_at > now() - make_interval(secs => :secs){where} "
                                          "ORDER BY created_at DESC, ('job:' || CAST(id AS TEXT)) COLLATE \"C\" DESC LIMIT :lim", **params)).mappings().all()
                for r in rows:
                    spec = mc.ALL.get(r["model_slot"])
                    k = "image" if r["action"] == "photo_edit" else {"video": "video", "music": "audio", "voice": "audio"}.get(getattr(spec, "kind", ""), "image")
                    items.append({"kind": k, "ts": r["created_at"], "key": f"job:{r['id']}", "row": dict(r)})
        items.sort(key=lambda x: (x["ts"], x["key"].encode()), reverse=True)
        return items[:limit], len(items) > limit
