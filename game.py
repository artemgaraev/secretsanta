import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from random import SystemRandom
from tempfile import NamedTemporaryFile


# With fewer participants, knowing your recipient also reveals your giver.
MIN_PARTICIPANTS = 4


@dataclass(frozen=True)
class User:
    FirstName: str
    LastName: str
    TgId: int
    Info: str
    Id: int

    @property
    def full_name(self) -> str:
        return f"{self.FirstName} {self.LastName}"


class Game:
    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}

        self.admin_id: int | None = data.get("admin_id")
        users = (User(**row) for row in data.get("users", []))
        self.users = {user.TgId: user for user in users}
        self.next_id: int = data.get("next_id", 1)
        pending = data.get("pending")
        self.pending = None if pending is None else {
            int(giver): recipient for giver, recipient in pending.items()
        }

    def _save(self, **changes) -> None:
        admin_id = changes.get("admin_id", self.admin_id)
        users = changes.get("users", self.users)
        next_id = changes.get("next_id", self.next_id)
        pending = changes.get("pending", self.pending)
        data = {
            "admin_id": admin_id,
            "users": [asdict(user) for user in users.values()],
            "next_id": next_id,
            "pending": pending,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            try:
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temporary_path.replace(self.path)
            finally:
                temporary_path.unlink(missing_ok=True)

        self.admin_id = admin_id
        self.users = users
        self.next_id = next_id
        self.pending = pending

    def register_start(self, tg_id: int) -> None:
        if self.admin_id is None:
            self._save(admin_id=tg_id)

    def create_user(self, tg_id: int, first_name: str, last_name: str, info: str) -> None:
        self.save_user(User(first_name, last_name, tg_id, info, self.next_id))

    def save_user(self, user: User) -> None:
        next_id = self.next_id + (user.TgId not in self.users)
        self._save(users={**self.users, user.TgId: user}, next_id=next_id)

    def delete_user(self, tg_id: int) -> None:
        users = self.users.copy()
        del users[tg_id]
        self._save(users=users)

    def start_draw(self) -> None:
        if self.pending is not None:
            raise ValueError("The draw has already started")
        givers = list(self.users)
        recipients = givers.copy()
        if len(givers) < MIN_PARTICIPANTS:
            raise ValueError(f"At least {MIN_PARTICIPANTS} participants are required")
        random = SystemRandom()
        while True:
            random.shuffle(recipients)
            if all(giver != recipient for giver, recipient in zip(givers, recipients)):
                break
        self._save(pending=dict(zip(givers, recipients)))

    def mark_delivered(self, giver: int) -> None:
        if self.pending is None:
            raise ValueError("The draw has not started")
        pending = self.pending.copy()
        del pending[giver]
        self._save(pending=pending)
