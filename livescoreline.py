"""Live scores for your Premier League and NBA teams. Run: pip install PySide6, then python live_scores.py"""
import json
import sys
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFrame, QGraphicsDropShadowEffect,
    QGridLayout, QHBoxLayout, QLabel, QListWidget, QMainWindow, QPushButton,
    QScrollArea, QVBoxLayout, QWidget)

API = "https://site.api.espn.com/apis/site/v2/sports"
LEAGUES = {"Premier League": "soccer/eng.1", "NBA": "basketball/nba"}
SAVE_FILE = Path.home() / ".live_scores_teams.json"


def get_json(url):
    with urlopen(url, timeout=10) as response:
        return json.load(response)


def fetch_teams(path):
    data = get_json(f"{API}/{path}/teams?limit=100")
    teams = data["sports"][0]["leagues"][0]["teams"]
    return sorted(t["team"]["displayName"] for t in teams)


def fetch_games(path):
    """ESPN rejects date ranges, so ask for whole months and trim to our window."""
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=3), now + timedelta(days=7)
    games = []
    for month in sorted({f"{start:%Y%m}", f"{end:%Y%m}"}):
        url = f"{API}/{path}/scoreboard?dates={month}&limit=500"
        games += get_json(url).get("events", [])
    return [g for g in games
            if start <= datetime.fromisoformat(g["date"].replace("Z", "+00:00")) <= end]


def to_row(league, event):
    comp = event["competitions"][0]
    side = {c["homeAway"]: c for c in comp["competitors"]}
    home, away = side["home"], side["away"]
    names = (home["team"]["displayName"], away["team"]["displayName"])
    state = event["status"]["type"]["state"]  # pre, in, post
    kickoff = datetime.fromisoformat(event["date"].replace("Z", "+00:00")).astimezone()
    score = "vs" if state == "pre" else f"{home['score']} - {away['score']}"
    detail = f"{kickoff:%a %d %b at %H:%M}"
    if state != "pre":
        detail = f"{event['status']['type']['shortDetail']}   |   {detail}"
    order = {"in": 0, "pre": 1, "post": 2}[state]
    when = -kickoff.timestamp() if state == "post" else kickoff.timestamp()
    links = event.get("links") or [{}]
    return {"sort": (order, when), "names": names, "state": state,
            "title": f"{names[0]}   {score}   {names[1]}",
            "detail": f"{league}   |   {detail}", "link": links[0].get("href")}


BG, PANEL, INK, MUTED, BLUE = "#e4f1fa", "#eef7fd", "#1d272e", "#6d7f8c", "#1590c0"
# state: (card title, subtitle, gradient top, gradient bottom, badge, badge bg, badge fg)
STATES = {
    "in": ("Live now", "Games in play", "#149fd1", "#0a6f9c", "LIVE", "#cdeaf7", "#0a6f9c"),
    "pre": ("Upcoming", "Next 7 days", "#10c795", "#07875f", "UPCOMING", "#fde3c8", "#c65d00"),
    "post": ("Results", "Last 3 days", "#ff7412", "#b84300", "COMPLETED", "#c8ece3", "#0b7a5c"),
}
STYLE = f"""
QWidget {{ font-family: 'Segoe UI'; font-size: 13px; color: {INK}; }}
QMainWindow, QDialog, #page, QScrollArea {{ background: {BG}; border: none; }}
#side {{ background: {PANEL}; }}
#row {{ background: {PANEL}; border: 1px solid white; border-radius: 18px; }}
QPushButton {{ background: {INK}; color: white; border: none; border-radius: 18px;
    min-height: 36px; padding: 0 20px; font-weight: bold; }}
QPushButton:hover {{ background: #34454f; }}
QPushButton#nav {{ background: transparent; color: {MUTED}; text-align: left; }}
QPushButton#nav:checked {{ background: {BLUE}; color: white; }}
"""


def label(text, size=13, colour=INK, bold=False):
    w = QLabel(text)
    w.setStyleSheet(f"font-size: {size}px; color: {colour}; background: transparent; "
                    f"border: none; font-weight: {'bold' if bold else 'normal'};")
    return w


def shadow(widget, colour="#5a7890", alpha=70, blur=32):
    effect = QGraphicsDropShadowEffect(widget)
    tint = QColor(colour)
    tint.setAlpha(alpha)
    effect.setColor(tint)
    effect.setBlurRadius(blur)
    effect.setOffset(0, 9)
    widget.setGraphicsEffect(effect)
    return widget


def button(text, command, name=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda _=False: command())
    return b


class WaveCard(QFrame):
    def __init__(self, title, subtitle, top, bottom, command):
        super().__init__()
        self.colours = top, bottom
        self.setMinimumHeight(140)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        head = QHBoxLayout()
        names = QVBoxLayout()
        names.addWidget(label(title, 17, "white", True))
        names.addWidget(label(subtitle, 13, "#e8f6fc"))
        self.count = label("00", 32, "white", True)
        head.addLayout(names)
        head.addStretch()
        head.addWidget(self.count)
        box.addLayout(head)
        box.addStretch()
        box.addWidget(button(f"View {title.lower()}", command))
        shadow(self, bottom, 130)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        outline = QPainterPath()
        outline.addRoundedRect(0, 0, w, h, 24, 24)
        fill = QLinearGradient(0, 0, 0, h)
        fill.setColorAt(0, QColor(self.colours[0]))
        fill.setColorAt(1, QColor(self.colours[1]))
        p.fillPath(outline, fill)
        p.setClipPath(outline)
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.5))
        for shift in (0, 26):
            wave = QPainterPath(QPointF(0, h * 0.72 + shift))
            wave.cubicTo(w * 0.3, h * 0.2 + shift, w * 0.55, h * 0.95 + shift,
                         w, h * 0.05 + shift)
            p.drawPath(wave)


class Signals(QObject):
    done = Signal(object, object, object)  # callback, result, error


class ScoresApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.games, self.view, self.busy = [], None, False
        try:
            self.favourites = set(json.loads(SAVE_FILE.read_text()))
        except (OSError, ValueError):
            self.favourites = set()
        self.signals = Signals()
        self.signals.done.connect(lambda cb, result, error: cb(result, error))
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self.setWindowTitle("My live scores")
        self.resize(1100, 700)

        root = QWidget(objectName="page")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)

        side = QFrame(objectName="side")
        side.setFixedWidth(180)
        menu = QVBoxLayout(side)
        menu.setContentsMargins(14, 22, 14, 22)
        logo = label("EJ", 34)
        logo.setFixedSize(92, 92)
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet("background: white; border-radius: 14px; font-size: 34px;")
        menu.addWidget(shadow(logo), alignment=Qt.AlignHCenter)
        menu.addSpacing(24)
        self.nav = {}
        for text, view in (("Dashboard", None), ("Live", "in"),
                           ("Upcoming", "pre"), ("Results", "post")):
            self.nav[view] = button(text, lambda v=view: self.show_view(v), "nav")
            self.nav[view].setCheckable(True)
            menu.addWidget(self.nav[view])
        menu.addStretch()
        menu.addWidget(button("My teams", self.choose_teams, "nav"))
        layout.addWidget(side)

        body = QVBoxLayout()
        body.setContentsMargins(10, 24, 10, 0)
        layout.addLayout(body)
        header = QHBoxLayout()
        header.setContentsMargins(20, 0, 20, 0)
        titles = QVBoxLayout()
        self.date = label("", 14, BLUE)
        self.status = label("", 13, MUTED)
        for w in (self.date, label("Welcome, EJ!", 30, INK, True), self.status):
            titles.addWidget(w)
        header.addLayout(titles, 1)
        header.addWidget(shadow(button("Refresh scores", self.refresh), alpha=110))
        body.addLayout(header)

        cards = QHBoxLayout()
        cards.setContentsMargins(20, 12, 20, 24)
        cards.setSpacing(16)
        self.cards = {}
        for state, info in STATES.items():
            self.cards[state] = WaveCard(*info[:4], lambda s=state: self.show_view(s))
            cards.addWidget(self.cards[state])
        body.addLayout(cards)
        heading = label("Your matches", 17, INK, True)
        heading.setContentsMargins(20, 0, 0, 0)
        body.addWidget(heading)
        self.scroll = QScrollArea(widgetResizable=True)
        body.addWidget(self.scroll, 1)
        self.draw()
        self.refresh()

    def show_view(self, view):
        self.view = view
        self.draw()

    def draw(self):
        self.date.setText(f"{datetime.now():%d %B, %Y}")
        for view, b in self.nav.items():
            b.setChecked(view == self.view)
        for state, card in self.cards.items():
            card.count.setText(f"{sum(g['state'] == state for g in self.games):02}")
        page = QWidget(objectName="page")
        rows = QVBoxLayout(page)
        rows.setContentsMargins(20, 10, 20, 20)
        rows.setSpacing(16)
        games = [g for g in self.games if self.view in (None, g["state"])]
        if not games:
            rows.addWidget(label("No matches to show. Check My teams or another tab.", 14, MUTED))
        for game in games:
            info = STATES[game["state"]]
            row = QFrame(objectName="row")
            line = QHBoxLayout(row)
            line.setContentsMargins(20, 12, 20, 12)
            text = QVBoxLayout()
            badge = label(info[4])
            badge.setStyleSheet(f"background: {info[5]}; color: {info[6]}; border-radius: 9px; "
                                "padding: 2px 10px; font-size: 11px; font-weight: bold;")
            text.addWidget(badge, alignment=Qt.AlignLeft)
            text.addWidget(label(game["title"], 16, INK, True))
            text.addWidget(label(game["detail"], 12, MUTED))
            line.addLayout(text, 1)
            if game["link"]:
                line.addWidget(button("View match",
                                      lambda url=game["link"]: webbrowser.open(url)))
            rows.addWidget(shadow(row, alpha=45, blur=24))
        rows.addStretch()
        self.scroll.setWidget(page)

    def run_in_background(self, work, callback):
        def task():
            try:
                result, error = work(), None
            except Exception as exc:
                result, error = None, exc
            self.signals.done.emit(callback, result, error)
        threading.Thread(target=task, daemon=True).start()

    def refresh(self):
        if self.busy:
            return
        self.timer.stop()
        self.busy = True
        self.status.setText("Updating...")
        self.run_in_background(self.load_games, self.show_games)

    def load_games(self):
        return [to_row(league, e) for league, path in LEAGUES.items()
                for e in fetch_games(path)]

    def show_games(self, games, error):
        self.busy = False
        delay = 60
        if error:
            self.status.setText(f"Update failed, retrying: {error}")
        else:
            mine = [g for g in games if self.favourites & set(g["names"])]
            self.games = sorted(mine, key=lambda g: g["sort"])
            if any(g["state"] == "in" for g in mine):
                delay = 20
            self.status.setText(f"Updated {datetime.now():%H:%M:%S}")
            self.draw()
        self.timer.start(delay * 1000)

    def choose_teams(self):
        def load():
            return {league: fetch_teams(path) for league, path in LEAGUES.items()}

        def pick(teams, error):
            if error:
                self.status.setText(f"Couldn't load teams: {error}")
                return
            dialog = QDialog(self)
            dialog.setWindowTitle("Choose teams")
            dialog.resize(520, 560)
            grid = QGridLayout(dialog)
            boxes = []
            for column, (league, names) in enumerate(teams.items()):
                grid.addWidget(label(league, 15, INK, True), 0, column)
                box = QListWidget()
                box.setSelectionMode(QAbstractItemView.MultiSelection)
                box.addItems(names)
                for i, name in enumerate(names):
                    box.item(i).setSelected(name in self.favourites)
                grid.addWidget(box, 1, column)
                boxes.append(box)
            grid.addWidget(button("Save teams", dialog.accept), 2, 0, 1, 2)
            if dialog.exec():
                self.favourites = {i.text() for b in boxes for i in b.selectedItems()}
                SAVE_FILE.write_text(json.dumps(sorted(self.favourites)))
                self.refresh()

        self.run_in_background(load, pick)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = ScoresApp()
    window.show()
    if not window.favourites:
        window.choose_teams()
    sys.exit(app.exec())
