"""All college-specific and secret settings, read from .env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _alts(name: str, default: str) -> tuple[str, ...]:
    """A '|'-separated list of accepted texts (any language), compared case-insensitively."""
    return tuple(x.strip() for x in os.getenv(name, default).split("|") if x.strip())


@dataclass(frozen=True)
class Labels:
    """Visible texts the grades parser looks for. Each is a tuple of
    alternatives; a page label matches if it starts with any of them.
    English guesses first, then the French used by French-language Omnivox."""
    grades_link: tuple[str, ...]
    documents_link: tuple[str, ...]
    assignments_link: tuple[str, ...]
    absences_link: tuple[str, ...]
    current_grade: tuple[str, ...]
    final_grade_sent: tuple[str, ...]
    final_marker: tuple[str, ...]
    class_average: tuple[str, ...]
    class_median: tuple[str, ...]
    category_weight: tuple[str, ...]
    category_your_average: tuple[str, ...]
    comment_by: tuple[str, ...]
    bonus: tuple[str, ...]


def load_labels() -> Labels:
    return Labels(
        grades_link=_alts("LABEL_GRADES_LINK", os.getenv(
            "LEA_GRADES_LINK_TEXT",  # older name, still honoured
            "Assessment grades|Evaluation grades|Assessment marks|Evaluation marks|Grades|Notes d'évaluation")),
        documents_link=_alts("LABEL_DOCUMENTS_LINK", "Course documents|Distributed documents|Documents de cours"),
        assignments_link=_alts("LABEL_ASSIGNMENTS_LINK", "Assignments|Travaux"),
        absences_link=_alts("LABEL_ABSENCES_LINK", "My absences|List of my absences|Liste de mes absences"),
        current_grade=_alts("LABEL_CURRENT_GRADE", "Current grade|Current mark|Note actuelle"),
        final_grade_sent=_alts("LABEL_FINAL_GRADE_SENT",
                               "Final grade sent|Final grade transmitted|Final grade submitted|Final mark|Note finale transmise"),
        final_marker=_alts("LABEL_FINAL_MARKER", "final|finale"),
        class_average=_alts("LABEL_CLASS_AVERAGE", "Average|Mean|Moyenne"),
        class_median=_alts("LABEL_CLASS_MEDIAN", "Median|Médiane"),
        category_weight=_alts("LABEL_CATEGORY_WEIGHT", "Weight|Poids"),
        category_your_average=_alts("LABEL_CATEGORY_YOUR_AVERAGE", "Your average|Your avg|Votre moy"),
        comment_by=_alts("LABEL_COMMENT_BY",
                         "left this comment|left the following comment|left a comment|wrote this comment|a laissé"),
        bonus=_alts("LABEL_BONUS", "Bonus|Boni"),
    )


@dataclass(frozen=True)
class Settings:
    base_url: str
    student_id: str
    password: str
    two_factor: bool
    api_key: str
    port: int
    login_path: str
    login_marker: str
    home_path: str
    user_selector: str
    password_selector: str
    delay_min: float
    delay_max: float
    session_file: Path
    events_path: str
    schedule_path: str
    exams_path: str
    cancellations_path: str
    cancellations_entry_path: str
    lea_path: str
    mio_list_path: str
    mio_message_path: str
    mio_allow_open_unread: bool
    mio_restore_unread: bool
    lea_allow_download_new: bool
    lea_allow_open_unread_communiques: bool
    mio_reread_path: str
    locale: str
    labels: Labels

    def __repr__(self) -> str:  # never print secrets by accident
        return f"Settings(base_url={self.base_url!r}, two_factor={self.two_factor})"

    def url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return self.base_url + "/" + path.lstrip("/")


def load_settings() -> Settings:
    base_url = os.getenv("OMNIVOX_URL", "").strip().rstrip("/")
    if not base_url.startswith("https://"):
        raise SystemExit("Set OMNIVOX_URL in .env (e.g. https://yourcollege.omnivox.ca)")
    if "yourcollege" in base_url:
        raise SystemExit("OMNIVOX_URL in .env is still the example. Put your college's "
                         "Omnivox address (the one in your browser when you log in).")
    session_file = Path(os.getenv("SESSION_FILE", "session.json"))
    if not session_file.is_absolute():
        session_file = ROOT / session_file
    return Settings(
        base_url=base_url,
        student_id=os.getenv("OMNIVOX_STUDENT_ID", "").strip(),
        password=os.getenv("OMNIVOX_PASSWORD", ""),
        two_factor=_bool("TWO_FACTOR", True),
        api_key=os.getenv("API_KEY", "").strip(),
        port=int(os.getenv("PORT", "8000")),
        login_path=os.getenv("OMNIVOX_LOGIN_PATH", "/Login/Account/Login"),
        login_marker=os.getenv("OMNIVOX_LOGIN_MARKER", "/Login/"),
        home_path=os.getenv("OMNIVOX_HOME_PATH", "/intr/"),
        user_selector=os.getenv(
            "LOGIN_USER_SELECTOR",
            'input[name="NoDA"], input[name="Identifiant"], input#Identifiant',
        ),
        password_selector=os.getenv(
            "LOGIN_PASSWORD_SELECTOR",
            'input[name="PasswordEtu"], input[name="Password"], input[type="password"]',
        ),
        delay_min=float(os.getenv("REQUEST_DELAY_MIN", "1.5")),
        delay_max=float(os.getenv("REQUEST_DELAY_MAX", "4.0")),
        session_file=session_file,
        events_path=os.getenv("OMNIVOX_EVENTS_PATH", "/intr/"),
        cancellations_path=os.getenv("OMNIVOX_CANCELLATIONS_PATH", "/intr/Module/CoursAnnules/Liste.aspx"),
        cancellations_entry_path=os.getenv(
            "OMNIVOX_CANCELLATIONS_ENTRY_PATH",
            "/intr/Module/ServicesExterne/Skytech.aspx?IdServiceSkytech=Skytech_Omnivox&lk=%2fintr%2fModule%2fCoursAnnules%2fListe.aspx&IdService=CRSA",
        ),
        exams_path=os.getenv(
            "OMNIVOX_EXAMS_PATH",
            "/intr/Module/ServicesExterne/Skytech.aspx?IdServiceSkytech=Skytech_Omnivox&lk=%2festd%2fhrex%2fExamen.ovx&IdService=HOREX",
        ),
        schedule_path=os.getenv(
            "OMNIVOX_SCHEDULE_PATH",
            "/intr/Module/ServicesExterne/Skytech.aspx?IdServiceSkytech=Skytech_Omnivox&lk=%2festd%2fhrre%2fHoraire.ovx&IdService=HOR",
        ),
        lea_path=os.getenv(
            "OMNIVOX_LEA_PATH",
            "/intr/Module/ServicesExterne/Skytech.aspx?IdServiceSkytech=Skytech_Omnivox&lk=%2festd%2fcvie&IdService=CVIE",
        ),
        mio_list_path=os.getenv(
            "OMNIVOX_MIO_LIST_PATH",
            "/WebApplication/Module.MIOE/Commun/Message/MioListe.aspx?NomCategorie=SEARCH_FOLDER_MioRecu",
        ),
        mio_message_path=os.getenv(
            "OMNIVOX_MIO_MESSAGE_PATH", "/WebApplication/Module.MIOE/Commun/Message/MioDetail.aspx?m={id}"
        ),
        # Opening an unread message marks it read on Omnivox; refused unless true.
        mio_allow_open_unread=_bool("MIO_ALLOW_OPEN_UNREAD", False),
        # After opening an unread message, turn on its "À relire" marker so it
        # shows as unread again in Omnivox (the sender may still see it as read).
        mio_restore_unread=_bool("MIO_RESTORE_UNREAD", True),
        # Downloading a new Léa document removes its "new" star on Omnivox.
        lea_allow_download_new=_bool("LEA_ALLOW_DOWNLOAD_NEW", False),
        # Opening an unread Léa announcement marks it read on Omnivox.
        lea_allow_open_unread_communiques=_bool("LEA_ALLOW_OPEN_UNREAD_COMMUNIQUES", False),
        mio_reread_path=os.getenv(
            "OMNIVOX_MIO_REREAD_PATH",
            "/WebApplication/Module.MIOE/Commun/Message/SetEtatIndicateur.asmx/ChangeIndicateurARelire",
        ),
        # Language the browser asks for. Omnivox mostly uses your account's
        # language; this only matters where it doesn't.
        locale=os.getenv("OMNIVOX_LOCALE", "fr-CA"),
        labels=load_labels(),
    )
