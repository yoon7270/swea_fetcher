"""설정 페이지 (스펙 §6.4): 계정(루트·ID·비밀번호) / GitHub 연동(M7) / 진단·업데이트(M6) / 세션·계정 삭제. QScrollArea 안."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QRadioButton,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ... import platform_text, ai_engine, ai_models, config, content_cache, doctor, gitops, service, solved, solved_sync, update
from ...config import Settings
from ...errors import AiError
from ..coach_widgets import ask_consent, has_consent, reset_consents
from .. import motion
from ..theme import tokens
from ..theme.bus import bus
from ..widgets import (
    Banner,
    Button,
    CollapsibleBox,
    ColorChip,
    ColorPicker,
    ComboBox,
    FollowChip,
    PageColumn,
    SegmentedControl,
    ThemeChip,
    Toggle,
    make_busy_bar,
    set_class,
    set_invalid,
)
from ..workers import CoachWorker, FuncWorker, LoginWorker



REDUCE_MOTION_KEY = "ui/reduce_motion"  # main_window.REDUCE_MOTION_KEY 와 같은 QSettings 키 (순환 import 를 피해 여기에도 둔다)


def _card_box() -> tuple[QFrame, QVBoxLayout]:
    """설정 카드: 무테 흰 면, 패딩 24, 항목 간격 16 (스펙 §16.5)."""
    card = QFrame()
    set_class(card, "card")
    v = QVBoxLayout(card)
    m = tokens.SPACE * 3
    v.setContentsMargins(m, m, m, m)
    v.setSpacing(tokens.SPACE * 2)
    return card, v


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    set_class(lab, "hint")
    lab.setWordWrap(True)
    return lab


def _field(label: str, body, hint: QLabel | None = None, buddy=None, err: QLabel | None = None) -> QVBoxLayout:
    """레이블 위 · 입력 아래 · 설명(hint) 입력 아래 4px · 오류 문구 (스펙 §16.5 — QFormLayout WrapAllRows 와 같은 모양)."""
    box = QVBoxLayout()
    box.setSpacing(tokens.SPACE // 2)
    lab = QLabel(label)
    set_class(lab, "muted")
    if buddy is not None:
        lab.setBuddy(buddy)
    box.addWidget(lab)
    if isinstance(body, QWidget):
        box.addWidget(body)
    else:
        box.addLayout(body)
    for extra in (hint, err):
        if extra is not None:
            box.addWidget(extra)
    return box


def _left(w: QWidget) -> QHBoxLayout:
    """위젯을 자기 크기로 왼쪽에 둔다."""
    r = QHBoxLayout()
    r.addWidget(w)
    r.addStretch(1)
    return r


def _divider() -> QFrame:
    line = QFrame()
    set_class(line, "divider")
    line.setFixedHeight(1)
    return line


def _toggle_row(toggle: "Toggle", hint: str) -> QWidget:
    """즉시 저장 옵션 행: 글자(왼쪽)+스위치(오른쪽) 아래에 설명 hint (스펙 §16.5)."""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(0)
    v.addWidget(toggle)
    v.addWidget(_hint(hint))
    return w



class SettingsPage(QWidget):
    busy_changed = Signal(bool, str)
    settings_changed = Signal()  # 저장/삭제 후 MainWindow 가 load_settings 를 다시 시도
    status_message = Signal(str)
    cache_settings_changed = Signal()  # 지문 캐시 사용 토글 (문제 탭 안내문 갱신용)
    heat_color_changed = Signal()  # 풀이 잔디 색 변경 (M20) — 성장 탭이 즉시 다시 칠한다
    theme_changed = Signal(str)  # 테마(색 조합) 변경 (M21, 하위 호환용 — 메인은 appearance_changed 를 쓴다). 인자 = 테마 key
    appearance_changed = Signal(str, str)  # 화면 모드·테마 변경 (M22) — 메인이 팔레트·QSS 를 다시 적용한다. 인자 = (color_mode, theme_key)
    coach_settings_changed = Signal()  # AI 코치 설정·기록 변경 (엔진·오답 기준·복습일·기록 지우기) — 메인이 설정 객체·배지를 갱신

    def __init__(self, qsettings: QSettings, config_dir: Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.qs = qsettings
        self.config_dir = Path(config_dir) if config_dir is not None else config.CONFIG_DIR
        self.settings: Settings | None = None
        self._worker: LoginWorker | None = None
        self._doctor_worker: FuncWorker | None = None
        self._git_worker: FuncWorker | None = None
        self._ai_detect_worker: FuncWorker | None = None
        self._ai_ping_worker: CoachWorker | None = None
        self._type_worker: FuncWorker | None = None  # 풀이 유형 분류 진행도 읽기 (M24.2)
        self._type_models: list = []  # Codex 가 캐시한 모델 목록 (감지 때 채움)
        self._claude_found = False
        self._type_model_saved = ai_models.AUTO
        self._loading_ai = False
        self._last_ai_status = None  # 마지막 감지 결과 (엔진 콤보가 바뀌면 보조 문구만 다시 그린다)
        self._ai_status_stale = True
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        col = PageColumn()  # 본문 최대 폭 840 + 가운데 정렬 (스펙 §16.5)
        scroll.setWidget(col)
        outer.addWidget(scroll)
        root = col.body
        root.setSpacing(tokens.SPACE * 2)

        title = QLabel("설정")
        set_class(title, "title")
        root.addWidget(title)
        self.busy = make_busy_bar()
        root.addWidget(self.busy)
        self.banner = Banner()
        root.addWidget(self.banner)

        def section(text: str) -> None:
            lab = QLabel(text)
            set_class(lab, "section")
            root.addSpacing(tokens.SPACE)
            root.addWidget(lab)

        # --- 계정
        section("계정")
        card, v = _card_box()
        self.root_edit = QLineEdit()
        self.root_edit.setObjectName("RootInput")
        self.root_edit.setPlaceholderText(platform_text.example_root())
        browse = Button("찾아보기")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.setSpacing(tokens.BTN_GAP)  # 입력과 [찾아보기] 사이 12
        row.addWidget(self.root_edit, 1)
        row.addWidget(browse)
        self.root_err = self._err_label()
        self.id_edit = QLineEdit()
        self.id_edit.setObjectName("IdInput")
        self.id_edit.setPlaceholderText("SWEA 로그인 ID (이메일)")
        self.id_err = self._err_label()
        self.pw_edit = QLineEdit()
        self.pw_edit.setObjectName("PwInput")
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw_edit.setPlaceholderText("변경할 때만 입력")
        self.pw_show = QCheckBox("표시")
        self.pw_show.toggled.connect(lambda on: self.pw_edit.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        pw_row = QHBoxLayout()
        pw_row.setSpacing(tokens.BTN_GAP)
        pw_row.addWidget(self.pw_edit, 1)
        pw_row.addWidget(self.pw_show)
        self.pw_err = self._err_label()
        v.addLayout(_field("루트 폴더", row, _hint("swea\\{주제}\\{번호}\\ 가 만들어질 상위 폴더"), self.root_edit, self.root_err))
        v.addLayout(_field("SWEA ID", self.id_edit, None, self.id_edit, self.id_err))
        v.addLayout(_field("비밀번호", pw_row, _hint("Windows 자격 증명 관리자에만 저장됩니다. 이미 저장돼 있으면 비워 두어도 됩니다"), self.pw_edit, self.pw_err))
        btns = QHBoxLayout()
        btns.setSpacing(tokens.BTN_GAP)  # [저장 후 로그인 확인] [저장만] 사이 12
        self.save_btn = Button("저장 후 로그인 확인")
        set_class(self.save_btn, "primary")
        self.save_only_btn = Button("저장만")
        btns.addWidget(self.save_btn)
        btns.addWidget(self.save_only_btn)
        btns.addStretch(1)
        v.addLayout(btns)
        root.addWidget(card)

        # 검증 타임아웃 설정은 없앴다: 문제 지문의 "Python의 경우 N초" 를 따른다 (M25, service.check_timeout)

        # --- GitHub 연동 (M7)
        section("GitHub 연동")
        card5, v5 = _card_box()
        self.git_status = QLabel("확인 중…")
        self.git_status.setWordWrap(True)
        self.git_status.setOpenExternalLinks(True)
        self.git_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.sync_now_btn = Button("지금 동기화")
        repo_row = QHBoxLayout()
        repo_row.setSpacing(tokens.BTN_GAP)
        repo_row.addWidget(self.git_status, 1)
        repo_row.addWidget(self.sync_now_btn, 0, Qt.AlignmentFlag.AlignTop)
        v5.addLayout(_field("저장소", repo_row))
        self.commit_template = QLineEdit()
        self.commit_template.setPlaceholderText(gitops.DEFAULT_COMMIT_TEMPLATE)
        self.commit_template.setAccessibleName("커밋 메시지 템플릿")
        v5.addLayout(_field("커밋 메시지", self.commit_template, _hint("변수: {num} {title} {topic} {date} — 비우면 기본값. 입력 후 Enter 또는 포커스 이동으로 저장"), self.commit_template))
        v5.addWidget(_divider())
        self.auto_push = Toggle("GitHub 자동 동기화 켜기")
        v5.addWidget(_toggle_row(self.auto_push, "선택한 시점마다 확인 없이 GitHub 에 올라갑니다. 공용 PC 에선 자리 반납 시 logout --all 과 git 자격증명 정리를 잊지 마세요"))
        # 범위
        self.scope_problem = QRadioButton("문제 폴더만")
        self.scope_root = QRadioButton("루트 전체 (swea 폴더의 모든 변경, .gitignore 제외)")
        self.scope_group = QButtonGroup(self)
        self.scope_group.addButton(self.scope_problem)
        self.scope_group.addButton(self.scope_root)
        self.scope_problem.setChecked(True)
        scope_row = QHBoxLayout()
        scope_row.setSpacing(tokens.SPACE * 3)
        scope_row.addWidget(self.scope_problem)
        scope_row.addWidget(self.scope_root)
        scope_row.addStretch(1)
        v5.addLayout(_field("범위", scope_row))
        # 시점
        self.on_pass = QCheckBox("SWEA 제출 Pass")
        self.on_check = QCheckBox("로컬 검증 통과")
        self.on_save = QCheckBox("저장 직후")
        self.on_watch = QCheckBox("변경 감지 — 앱이 켜져 있는 동안 파일이 바뀌면 90초 뒤 자동 (버튼 불필요)")
        self.on_pass.setChecked(True)
        when_box = QVBoxLayout()
        when_row = QHBoxLayout()
        when_row.setSpacing(tokens.SPACE * 3)
        for w in (self.on_pass, self.on_check, self.on_save):
            when_row.addWidget(w)
        when_row.addStretch(1)
        when_box.addLayout(when_row)
        when_box.addWidget(self.on_watch)
        v5.addLayout(_field("시점", when_box))
        self.sync_on_close = QCheckBox("앱 종료 시 남은 변경 동기화")
        v5.addWidget(self.sync_on_close)
        root.addWidget(card5)

        # --- 문제 지문 (M12)
        section("문제 지문")
        card6, v6 = _card_box()
        self.auto_open_problem = QCheckBox("저장 후 문제 탭으로 이동")
        self.auto_open_problem.setChecked(self.qs.value("fetch/auto_open_problem", True, type=bool))
        self.cache_enabled = QCheckBox("지문 캐시 사용 (최근 50건을 다시 볼 수 있게 이 PC 에 보관)")
        self.cache_enabled.setChecked(self.qs.value("problem/cache_enabled", True, type=bool))
        self.cache_clear_btn = Button("캐시 지우기")
        v6.addWidget(self.auto_open_problem)
        cache_row = QHBoxLayout()
        cache_row.setSpacing(tokens.BTN_GAP)
        cache_row.addWidget(self.cache_enabled, 1)
        cache_row.addWidget(self.cache_clear_btn)
        v6.addLayout(cache_row)
        v6.addWidget(_hint("지문은 풀이 폴더에 저장되지 않으며 GitHub 로 올라가지 않습니다. 캐시는 설정 폴더(~/.swea-fetch/cache)에만 있습니다"))
        root.addWidget(card6)

        # --- AI 코치 (M17)
        section("AI 코치")
        card7, v7 = _card_box()
        self.ai_engine = ComboBox()
        self.ai_engine.setObjectName("AiEngineCombo")
        for value, text in (
            ("auto", "자동 (Codex 우선)"),
            ("codex", ai_engine.ENGINE_LABELS["codex"]),
            ("claude", ai_engine.ENGINE_LABELS["claude"]),
            ("both", "GPT & Claude (둘 다)"),
        ):
            self.ai_engine.addItem(text, value)
        self.ai_both_hint = QLabel("GPT 와 Claude 에 각각 1번씩 요청하고 답 2개를 나란히 보여줍니다 (각 서비스에서 쓰는 양은 한 곳만 쓸 때와 같습니다).")  # 둘 다 모드에서만
        self.ai_both_hint.setObjectName("AiBothHint")
        set_class(self.ai_both_hint, "hint")
        self.ai_both_hint.setWordWrap(True)
        self.ai_both_hint.hide()
        self.ai_engine.setAccessibleName("AI 엔진")
        self.ai_engine.setMinimumWidth(180)
        self.ai_status = QLabel("확인 중…")
        self.ai_status.setWordWrap(True)
        self.ai_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ai_detect_btn = Button("다시 감지")
        self.ai_test_btn = Button("연결 테스트")
        self.ai_test_btn.setToolTip("테스트 문장만 보내 엔진이 응답하는지 확인합니다 (코드·지문은 보내지 않음)")
        self.ai_note = QLabel()  # 환경변수 API 키 경고 / 설치 안내
        set_class(self.ai_note, "hint")
        self.ai_note.setWordWrap(True)
        self.ai_note.hide()
        self.ai_threshold = QSpinBox()
        self.ai_threshold.setObjectName("AiThresholdSpin")
        self.ai_threshold.setRange(*config.AI_WRONG_THRESHOLD_RANGE)
        self.ai_threshold.setSuffix(" 회")
        self.ai_threshold.setFixedWidth(96)
        # 화살표는 QSS(::up-button/::down-button width 0)로 숨긴다. NoButtons 는 Qt 6.12 + Fusion 에서
        # 내부 입력 칸 폭을 1px 로 계산해 값이 안 보이고 글자 조각만 점처럼 남는다.
        self.review_days = QSpinBox()
        self.review_days.setObjectName("ReviewDaysSpin")
        self.review_days.setRange(*config.REVIEW_DAYS_RANGE)
        self.review_days.setSuffix(" 일")
        self.review_days.setFixedWidth(96)
        for spin in (self.ai_threshold, self.review_days):
            # QSS padding 은 숫자 칸 안쪽 입력 칸에 먹지 않아 글자가 왼쪽 끝에 붙는다 → 다른 입력 칸과 같은 들여쓰기를 직접 준다.
            spin.findChild(QLineEdit).setTextMargins(tokens.SPACE * 2 - 4, 0, 0, 0)
        self.ai_consent_reset_btn = Button("AI 전송 동의 초기화")
        self.ai_clear_btn = Button("AI 기록 지우기")  # 아래 "위험 영역" 카드에 놓인다
        set_class(self.ai_clear_btn, "danger")
        self.ai_clear_btn.setToolTip("응답 캐시·오답 횟수·복습 일정·성장 기록을 지웁니다")
        engine_box = QVBoxLayout()
        engine_box.setSpacing(tokens.SPACE // 2)
        engine_box.addWidget(self.ai_engine, 0, Qt.AlignmentFlag.AlignLeft)
        engine_box.addWidget(self.ai_both_hint)
        v7.addLayout(_field("엔진", engine_box, None, self.ai_engine))
        status_row = QHBoxLayout()
        status_row.setSpacing(tokens.BTN_GAP)
        status_row.addWidget(self.ai_status, 1)
        status_row.addWidget(self.ai_detect_btn, 0, Qt.AlignmentFlag.AlignTop)
        v7.addLayout(_field("감지 상태", status_row, self.ai_note))
        v7.addLayout(_field("연결", _left(self.ai_test_btn)))
        th_row = QHBoxLayout()
        th_row.setSpacing(tokens.BTN_GAP)
        th_row.addWidget(self.ai_threshold)
        th_row.addWidget(_hint("이 횟수 이상 틀리면 정답 풀이를 제안합니다"), 1)
        v7.addLayout(_field("오답 기준", th_row, None, self.ai_threshold))
        rv_row = QHBoxLayout()
        rv_row.setSpacing(tokens.BTN_GAP)
        rv_row.addWidget(self.review_days)
        rv_row.addWidget(_hint("정답 풀이를 본 뒤 다시 풀기를 권유할 때까지의 일수"), 1)
        v7.addLayout(_field("복습", rv_row, None, self.review_days))
        ai_btns = QHBoxLayout()
        ai_btns.setSpacing(tokens.BTN_GAP)
        ai_btns.addWidget(self.ai_consent_reset_btn)
        ai_btns.addStretch(1)
        v7.addLayout(ai_btns)
        v7.addWidget(_hint("버튼을 누를 때만 지문·코드가 AI 로 전송됩니다. 기록은 ~/.swea-fetch/coach 에만 있고 GitHub 로 올라가지 않습니다."))
        root.addWidget(card7)

        # --- 성장 기록 (M19)
        section("성장 기록")
        card8, v8 = _card_box()
        self.growth_enabled = Toggle("성장 기록 사용")
        self.growth_enabled.setObjectName("GrowthEnabledCheck")
        self.growth_comment = Toggle("주간 AI 코멘트 자동 생성")
        self.growth_comment.setObjectName("GrowthCommentCheck")
        self.recommend_enabled = Toggle("오늘의 추천 표시")  # M24
        self.recommend_enabled.setObjectName("RecommendEnabledCheck")
        self.recommend_ai = Toggle("추천에 AI 풀이 유형·약점 분석 사용")
        self.recommend_ai.setObjectName("RecommendAiCheck")
        self.type_bg = Toggle("백그라운드 유형 분류")  # M24.2
        self.type_bg.setObjectName("TypeBgCheck")
        self.type_progress = _hint("")
        self.type_progress.setObjectName("TypeProgressLabel")
        self.type_model = ComboBox()
        self.type_model.setObjectName("TypeModelCombo")
        self.type_model.setAccessibleName("유형 분류 모델")
        self.type_model.setMinimumWidth(220)
        gh3 = _hint("기록은 ~/.swea-fetch/coach/profile 에만 있고 GitHub 로 올라가지 않습니다. 풀이 잔디(하루에 푼 문제)도 여기에 저장됩니다.")
        self.growth_clear_btn = Button("성장 기록 지우기")  # 아래 "위험 영역" 카드에 놓인다
        set_class(self.growth_clear_btn, "danger")
        self.growth_clear_btn.setToolTip("분류 기록·주간 리포트·풀이 잔디를 지웁니다 (AI 응답 캐시·복습 일정은 그대로)")
        # 잔디 색 줄 (스펙 §17.10): [테마 색 따르기] · 프리셋 5색 원형 칩 · [직접 고르기](고정색이 프리셋이 아니면 그 색 칩이 대신함)
        heat_row = QHBoxLayout()
        heat_row.setSpacing(tokens.SPACE)
        self.heat_follow_chip = FollowChip()
        self.heat_follow_chip.clicked.connect(self._set_heat_follow)
        heat_row.addWidget(self.heat_follow_chip)
        self.heat_group = QButtonGroup(self)
        self.heat_group.setExclusive(False)  # 선택 상태는 _paint_heat_buttons 가 직접 관리 (따르기·프리셋·직접 고른 색 중 하나)
        self.heat_group.addButton(self.heat_follow_chip)
        self.heat_buttons: dict[str, ColorChip] = {}
        for name, hexv in solved.HEAT_PRESETS:
            b = ColorChip(hexv, name)
            b.setObjectName(f"HeatPreset_{hexv[1:]}")
            b.setToolTip(name)
            b.clicked.connect(lambda _c=False, v=hexv: self._set_heat_color(v))
            self.heat_group.addButton(b)
            self.heat_buttons[hexv] = b
            heat_row.addWidget(b)
        # 직접 고르기: 그라디언트 링 칩. 고정색이 프리셋이 아니면 그 색의 원형 칩이 같은 자리·같은 이름으로 대신한다. 누르면 색 패널 펼침/접힘
        self.heat_custom_btn = ColorChip(None, "직접 고르기")
        self.heat_custom_btn.setObjectName("HeatCustomButton")
        self.heat_custom_btn.setToolTip("원하는 색을 직접 고릅니다")
        self.heat_custom_btn.clicked.connect(self._toggle_heat_picker)
        self.heat_group.addButton(self.heat_custom_btn)
        heat_row.addWidget(self.heat_custom_btn)
        heat_row.addStretch(1)
        self.heat_mode, self.heat_color = self._read_heat_setting()
        self.heat_picker = ColorPicker()
        self.heat_picker.color_committed.connect(self._set_heat_color)
        self.heat_picker.reset_requested.connect(self._set_heat_follow)
        self.heat_picker.close_requested.connect(lambda: self.heat_picker_box.set_open(False))
        self.heat_picker_box = CollapsibleBox(self.heat_picker)
        self.heat_picker_box.setObjectName("HeatPickerBox")
        heat_col = QVBoxLayout()
        heat_col.setSpacing(tokens.SPACE)
        heat_col.addLayout(heat_row)
        heat_col.addWidget(self.heat_picker_box)
        # 잔디 기록 동기화 (M23, 스펙 §17.10): .env SWEA_SOLVED_SYNC. 비어 있으면 루트가 git 저장소+원격일 때 켜짐으로 표시
        self.heat_sync = Toggle("잔디 기록을 풀이 저장소에 함께 저장")
        self.heat_sync.setObjectName("HeatSyncToggle")
        self.heat_sync_row = _toggle_row(self.heat_sync, "여러 PC 에서 같은 잔디를 보려면 켜세요. 번호·제목·주제·날짜만 저장소에 올라갑니다(지문·코드 없음). 다른 PC 기록은 fetch 로 읽기만 하고 pull 은 하지 않습니다.")
        self.heat_sync_row.setObjectName("HeatSyncRow")
        self.heat_sync_note = _hint("")
        self.heat_sync_note.setObjectName("HeatSyncNote")
        self.heat_sync_note.setVisible(False)
        v8.addWidget(_toggle_row(self.growth_enabled, "AI 코치 응답에서 분류 태그만 저장합니다(코드·지문 저장 안 함). 끄면 태그 요청과 기록을 모두 멈춥니다."))
        v8.addWidget(_divider())
        v8.addWidget(_toggle_row(self.growth_comment, "주 1회, 집계 숫자와 분류 이름만 AI 로 보냅니다. 코드·지문·문제 번호는 보내지 않습니다."))
        v8.addWidget(_divider())
        v8.addWidget(_toggle_row(self.recommend_enabled, "SWEA 공개 문제 목록(약 1,160문제)을 주 1회 받아 수준에 맞는 문제를 추천합니다. 끄면 목록도 받지 않습니다."))
        v8.addWidget(_divider())
        v8.addWidget(_toggle_row(self.recommend_ai, "공개 문제 지문·제목을 보내 풀이 유형을 분류합니다(결과는 저장해 재사용). 내 코드·계정 정보는 보내지 않습니다. 약점 분석(하루 1회)에는 약점 분류 이름·수준 숫자·후보 문제 제목만 씁니다."))
        v8.addWidget(_divider())
        v8.addWidget(_toggle_row(self.type_bg, "앱이 켜져 있고 한가할 때 문제 목록 전체의 풀이 유형을 AI 로 조금씩 분류해 저장합니다 (AI 가 문제를 풀어 보는 풀이 설계로 정해요). 시간당 60문제·하루 400문제까지, 사용량 한도에 걸리면 그날은 멈춥니다. 끄면 성장 탭을 열 때의 분류만 합니다."))
        v8.addWidget(self.type_progress)
        v8.addLayout(_field("유형 분류 모델", _left(self.type_model), _hint("분류는 가벼운 모델로 충분해요. 자동은 Codex 의 가벼운 모델(Luna 계열)을 쓰고, 없으면 Codex 기본 모델 → Claude Haiku 순입니다. AI 코치 엔진 설정과 별개이고, 전송에 동의한 엔진만 쓰여요.")))
        v8.addWidget(_divider())
        v8.addLayout(_field("풀이 잔디 색", heat_col, _hint("성장 탭 맨 위 풀이 잔디의 색입니다. 기본은 현재 테마 색을 따라가고, 직접 고르면 그 색 하나로 고정됩니다. 기준색에서 4단계 농도가 만들어집니다.")))
        v8.addWidget(self.heat_sync_row)
        v8.addWidget(self.heat_sync_note)
        v8.addWidget(gh3)
        root.addWidget(card8)

        # --- 화면 (M21): 테마(색 조합) + 동작 줄이기. 선택 즉시 적용, QSettings 에 저장
        section("화면")
        card9, v9 = _card_box()
        self.mode_seg = SegmentedControl()
        self.mode_seg.setObjectName("ColorModeSegment")
        self.mode_seg.set_value(tokens.normalize_color_mode(self.qs.value(tokens.COLOR_MODE_SETTING_KEY, tokens.DEFAULT_COLOR_MODE)))
        self.mode_seg.selected_changed.connect(self._set_color_mode)
        v9.addLayout(_field("화면 모드", _left(self.mode_seg), _hint("시스템 따르기는 Windows 설정의 앱 모드를 따라가요.")))
        v9.addWidget(_divider())
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_chips: dict[str, ThemeChip] = {}
        saved_theme = tokens.get_theme(str(self.qs.value(tokens.THEME_SETTING_KEY, tokens.DEFAULT_THEME) or tokens.DEFAULT_THEME)).key
        theme_grid = QGridLayout()
        theme_grid.setHorizontalSpacing(tokens.SPACE)
        theme_grid.setVerticalSpacing(tokens.SPACE)
        for i, t in enumerate(tokens.THEMES):
            chip = ThemeChip(t.key, t.label, t.palette)
            chip.setChecked(t.key == saved_theme)
            chip.clicked.connect(lambda _c=False, k=t.key: self._set_theme(k))
            self.theme_group.addButton(chip)
            self.theme_chips[t.key] = chip
            theme_grid.addWidget(chip, i // 3, i % 3)
        theme_grid.setColumnStretch(3, 1)
        v9.addLayout(_field("테마 색", theme_grid, _hint("버튼·선택 표시·바닥 색의 조합입니다. 고르면 바로 바뀌고 다음 실행에도 유지됩니다. 풀이 잔디 색은 위 성장 기록에서 따로 고릅니다.")))
        v9.addWidget(_divider())
        self.reduce_motion = Toggle("동작 줄이기")
        self.reduce_motion.setObjectName("ReduceMotionToggle")
        self.reduce_motion.setChecked(bool(self.qs.value(REDUCE_MOTION_KEY, False, type=bool)))
        v9.addWidget(_toggle_row(self.reduce_motion, "화면 전환·버튼 효과 같은 움직임을 끕니다. Windows 의 '애니메이션 효과'가 꺼져 있으면 이 설정과 관계없이 항상 꺼집니다."))
        root.addWidget(card9)

        # --- 진단·업데이트 (M6 §3·§4)
        section("진단·업데이트")
        card4, v4 = _card_box()
        d4 = QLabel("문의할 때 이슈에 붙여넣을 진단 정보 (버전·Python·설정 상태). 비밀번호·쿠키는 포함되지 않습니다")
        set_class(d4, "muted")
        d4.setWordWrap(True)
        self.doctor_btn = Button("진단 정보 복사")
        self.doctor_btn.setToolTip("swea-fetch doctor 와 같은 내용을 클립보드로 복사합니다")
        self.update_check = QCheckBox("새 버전 알림 (하루 1회 GitHub Release 확인)")
        self.update_check.setChecked(not update.is_disabled(self.config_dir))
        drow = QHBoxLayout()
        drow.setSpacing(tokens.BTN_GAP)
        drow.addWidget(d4, 1)
        drow.addWidget(self.doctor_btn)
        v4.addLayout(drow)
        v4.addWidget(self.update_check)
        root.addWidget(card4)

        # --- 위험 영역: 지우는 동작은 한곳에 모은다 (danger 텍스트형, 확인 다이얼로그는 그대로 — 스펙 §7)
        section("위험 영역")
        card3, v3 = _card_box()
        self.logout_btn = Button("세션 삭제")
        self.logout_all_btn = Button("계정 정보까지 삭제")
        set_class(self.logout_all_btn, "danger")
        danger_rows = (
            ("저장된 로그인 세션만 지웁니다. 계정 정보는 유지", self.logout_btn),
            ("자리 반납용 — .env 와 자격 증명 관리자의 비밀번호까지 삭제", self.logout_all_btn),
            ("AI 응답 캐시·오답 횟수·복습 일정·성장 기록을 지웁니다", self.ai_clear_btn),
            ("분류 기록·주간 리포트·풀이 잔디를 지웁니다 (AI 응답 캐시·복습 일정은 그대로)", self.growth_clear_btn),
        )
        for i, (desc, btn) in enumerate(danger_rows):
            if i:
                v3.addWidget(_divider())
            r = QHBoxLayout()
            r.setSpacing(tokens.BTN_GAP)
            d = QLabel(desc)
            set_class(d, "muted")
            d.setWordWrap(True)
            r.addWidget(d, 1)
            r.addWidget(btn)
            v3.addLayout(r)
        root.addWidget(card3)
        root.addStretch(1)

        self.save_btn.clicked.connect(lambda: self.save(check=True))
        self.save_only_btn.clicked.connect(lambda: self.save(check=False))
        self.logout_btn.clicked.connect(lambda: self._logout(False))
        self.logout_all_btn.clicked.connect(lambda: self._logout(True))
        self.doctor_btn.clicked.connect(self.copy_doctor)
        self.auto_open_problem.toggled.connect(lambda on: self.qs.setValue("fetch/auto_open_problem", on))
        self.cache_enabled.toggled.connect(self._cache_toggled)
        self.cache_clear_btn.clicked.connect(self._clear_cache)
        self.update_check.toggled.connect(lambda on: update.set_disabled(self.config_dir, not on))
        self.ai_engine.currentIndexChanged.connect(self._ai_engine_changed)
        self.ai_threshold.editingFinished.connect(lambda: self._ai_number_saved("SWEA_AI_WRONG_THRESHOLD", self.ai_threshold.value(), "ai_wrong_threshold"))
        self.review_days.editingFinished.connect(lambda: self._ai_number_saved("SWEA_REVIEW_DAYS", self.review_days.value(), "review_days"))
        self.ai_detect_btn.clicked.connect(self._detect_ai)
        self.ai_test_btn.clicked.connect(self._ai_ping)
        self.ai_consent_reset_btn.clicked.connect(self._reset_ai_consent)
        self.ai_clear_btn.clicked.connect(self._clear_ai_records)
        self.growth_enabled.toggled.connect(lambda on: self._growth_toggled("SWEA_GROWTH", on))
        self.growth_comment.toggled.connect(lambda on: self._growth_toggled("SWEA_GROWTH_COMMENT", on))
        self.recommend_enabled.toggled.connect(lambda on: self._growth_toggled("SWEA_RECOMMEND", on))
        self.recommend_ai.toggled.connect(lambda on: self._growth_toggled("SWEA_RECOMMEND_AI", on))
        self.type_bg.toggled.connect(lambda on: self._growth_toggled("SWEA_TYPE_BG", on))
        self.type_model.currentIndexChanged.connect(self._type_model_changed)
        self.heat_sync.toggled.connect(self._heat_sync_toggled)
        self.growth_clear_btn.clicked.connect(self._clear_growth)
        self.reduce_motion.toggled.connect(self._reduce_motion_toggled)
        self._paint_heat_buttons()
        bus().changed.connect(self._paint_heat_buttons)  # 테마·모드가 바뀌면 칩 색(보정 후 색)·따르기 점·패널 미리보기를 다시 칠한다
        self.commit_template.editingFinished.connect(self._save_template)
        self.auto_push.clicked.connect(self._auto_push_clicked)
        self.scope_root.toggled.connect(self._scope_root_toggled)
        for w in (self.on_pass, self.on_check, self.on_save, self.on_watch):
            w.toggled.connect(lambda _c: self._save_autosync())
        self.scope_problem.toggled.connect(lambda _c: self._save_autosync())
        self.sync_on_close.toggled.connect(lambda on: self.qs.setValue("autosync/sync_on_close", on))
        self.sync_now_btn.clicked.connect(self._sync_now_clicked)
        for w, err in ((self.root_edit, self.root_err), (self.id_edit, self.id_err), (self.pw_edit, self.pw_err)):
            w.textEdited.connect(lambda _t, w=w, err=err: (set_invalid(w, False), err.hide()))

    @staticmethod
    def _err_label() -> QLabel:
        lab = QLabel()
        set_class(lab, "error")
        lab.hide()
        return lab

    # --- 상태 ---------------------------------------------------------------------
    def set_settings(self, settings: Settings | None) -> None:
        self.settings = settings
        values = config.read_env_file(self.config_dir)
        default_root = Path.home() / "Desktop" / "swea"
        fallback = values.get("SWEA_ROOT") or (str(default_root) if default_root.is_dir() else "")
        self.root_edit.setText(str(settings.root) if settings else fallback)
        self.id_edit.setText(settings.user_id if settings else (values.get("SWEA_ID") or ""))
        self.pw_edit.clear()
        # GitHub 연동 (M7)
        tpl = settings.commit_template if settings else (values.get("SWEA_COMMIT_TEMPLATE") or "")
        self.commit_template.setText("" if tpl == gitops.DEFAULT_COMMIT_TEMPLATE else tpl)
        self._loading_autosync = True
        self.auto_push.setChecked(bool(settings.auto_push) if settings else config._truthy(values.get("SWEA_AUTO_PUSH")))
        scope = settings.auto_push_scope if settings else (values.get("SWEA_AUTO_PUSH_SCOPE") or "problem")
        self.scope_root.setChecked(scope == "root")
        self.scope_problem.setChecked(scope != "root")
        on = set(settings.auto_push_on) if settings else {m.strip() for m in (values.get("SWEA_AUTO_PUSH_ON") or "pass").split(",")}
        self.on_pass.setChecked("pass" in on)
        self.on_check.setChecked("check" in on)
        self.on_save.setChecked("save" in on)
        self.on_watch.setChecked("watch" in on)
        self.sync_on_close.setChecked(self.qs.value("autosync/sync_on_close", True, type=bool))
        self.sync_on_close.setVisible(self.on_watch.isChecked())
        self._loading_autosync = False
        # AI 코치 (M17): 입력값 채우기 (저장 시그널이 돌지 않게 막고)
        self._loading_ai = True
        engine = settings.ai_engine if settings else (values.get("SWEA_AI_ENGINE") or "auto")
        self.ai_engine.setCurrentIndex(max(0, self.ai_engine.findData(engine)))
        self.ai_threshold.setValue(settings.ai_wrong_threshold if settings else 3)
        self.review_days.setValue(settings.review_days if settings else 3)
        self.growth_enabled.setChecked(settings.growth if settings else config._truthy(values.get("SWEA_GROWTH") or "1"))
        self.growth_comment.setChecked(settings.growth_comment if settings else config._truthy(values.get("SWEA_GROWTH_COMMENT") or "1"))
        self.growth_comment.setEnabled(self.growth_enabled.isChecked())
        self.recommend_enabled.setChecked(settings.recommend if settings else config._truthy(values.get("SWEA_RECOMMEND") or "1"))
        self.recommend_ai.setChecked(settings.recommend_ai if settings else config._truthy(values.get("SWEA_RECOMMEND_AI") or "1"))
        self.type_bg.setChecked(settings.type_bg if settings else config._truthy(values.get("SWEA_TYPE_BG") or "1"))
        self._type_model_saved = settings.type_model if settings else (values.get("SWEA_TYPE_MODEL") or ai_models.AUTO)
        self._fill_type_models()
        self._sync_recommend_enabled()
        self._load_heat_sync(settings, values)
        self._loading_ai = False
        self._ai_status_stale = True
        if self.isVisible():
            self._detect_ai()
            self._load_type_status()
        self._git_root = settings.root if settings else None
        self._git_status_stale = True
        if self.isVisible():
            self.refresh_git_status(self._git_root)
        else:
            self.git_status.setText("확인 중…" if self._git_root else "루트 폴더를 먼저 저장하세요")

    def showEvent(self, e) -> None:  # noqa: N802
        """저장소 상태는 페이지가 보일 때만 읽는다 (git 호출 수 절약, 테스트에서 불필요한 워커 방지)."""
        super().showEvent(e)
        if getattr(self, "_git_status_stale", False):
            self.refresh_git_status(getattr(self, "_git_root", None))
        if self._ai_status_stale:
            self._detect_ai()
        self._load_type_status()

    def wait_workers(self, ms: int = 5000) -> None:
        """창 닫힐 때 워커가 살아 있으면 기다린다 (QThread 가 실행 중 파괴되면 abort)."""
        if self._ai_ping_worker is not None and self._ai_ping_worker.isRunning():
            self._ai_ping_worker.cancel()  # 최대 5분 대기 금지 — 프로세스 트리를 먼저 종료
        for w in (self._git_worker, self._doctor_worker, self._worker, self._ai_detect_worker, self._ai_ping_worker, self._type_worker):
            if w is not None and w.isRunning():
                w.wait(ms)

    README_GIT_URL = "https://github.com/yoon7270/swea_fetcher#github-연동"

    def refresh_git_status(self, root: Path | None) -> None:
        """루트의 저장소 상태를 워커에서 읽어 표시 (git 호출 여러 번이라 UI 스레드에서 하지 않는다)."""
        if root is None:
            self.git_status.setText("루트 폴더를 먼저 저장하세요")
            return
        if self._git_worker is not None:
            return
        self._git_status_stale = False
        self.git_status.setText("확인 중…")
        self._git_worker = FuncWorker(lambda: (gitops.git_version(), gitops.find_repo(root)), self)
        self._git_worker.finished_ok.connect(self._show_git_status)
        self._git_worker.failed.connect(lambda t, h, d: self.git_status.setText(f"확인 실패: {t}"))
        self._git_worker.finished.connect(self._git_status_cleanup)
        self._git_worker.start()

    def _git_status_cleanup(self) -> None:
        self._git_worker = None

    def _show_git_status(self, info) -> None:
        version, repo = info
        link = f'<a href="{self.README_GIT_URL}">README \'GitHub 연동\'</a>'
        if version is None:
            self.git_status.setText(f"git 이 설치되어 있지 않습니다 — 커밋+푸시를 쓰려면 Git for Windows 설치 ({link})")
            return
        if repo is None:
            self.git_status.setText(f"저장소 아님 — 루트 폴더에서 git init 과 원격 설정이 필요합니다 ({link})")
            return
        branch = repo.branch or "(detached HEAD)"
        target = f" → {repo.upstream}" if repo.upstream else (" (upstream 없음 — 첫 푸시 때 설정)" if repo.remote else " (원격 없음)")
        self.git_status.setText(f"{repo.toplevel}<br>{branch}{target}")
        self.git_status.setToolTip(repo.remote or "")

    def _save_template(self) -> None:
        tpl = self.commit_template.text().strip()
        current = self.settings.commit_template if self.settings else gitops.DEFAULT_COMMIT_TEMPLATE
        if (tpl or gitops.DEFAULT_COMMIT_TEMPLATE) == current:
            return
        service.set_env_values(self.config_dir, SWEA_COMMIT_TEMPLATE=tpl or None)
        self.status_message.emit("커밋 메시지 템플릿을 저장했습니다")
        self.settings_changed.emit()

    def _auto_push_clicked(self, on: bool) -> None:
        """켤 때 경고 1회 (사용자 클릭에만 반응)."""
        if on:
            box = QMessageBox(QMessageBox.Icon.Warning, "GitHub 자동 동기화",
                              "선택한 시점마다 확인 없이 GitHub 에 올라갑니다.\n루트 전체를 고르면 풀이 외 파일도 포함됩니다.\n공용 PC 에선 자리 반납 시 logout --all 과 git 자격증명 정리를 잊지 마세요.\n\n켤까요?",
                              parent=self)
            ok = box.addButton("켜기", QMessageBox.ButtonRole.AcceptRole)
            cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel)
            box.setEscapeButton(cancel)
            box.exec()
            if box.clickedButton() is not ok:
                self.auto_push.setChecked(False)
                return
        self._save_autosync()
        self.status_message.emit("GitHub 자동 동기화를 " + ("켰습니다" if on else "껐습니다"))

    def _scope_root_toggled(self, on: bool) -> None:
        """루트 전체를 처음 고르면 올라갈 파일 수·예시를 보여주고 확인 (§5)."""
        if getattr(self, "_loading_autosync", False):
            return
        if on and self.settings is not None:
            files = self._root_pending_files()
            if files:
                sample = ", ".join(files[:5])
                box = QMessageBox(QMessageBox.Icon.Warning, "루트 전체 동기화",
                                  f"지금 루트에 미커밋 파일 {len(files)}개가 있습니다 — 예: {sample}\n\n루트 전체를 켜면 이 파일들도 GitHub 에 올라갑니다. .gitignore 로 제외를 권장합니다. 계속할까요?",
                                  parent=self)
                ok = box.addButton("루트 전체 사용", QMessageBox.ButtonRole.AcceptRole)
                cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(cancel)
                box.setEscapeButton(cancel)
                box.exec()
                if box.clickedButton() is not ok:
                    self.scope_problem.setChecked(True)
                    return
        self._save_autosync()

    def _root_pending_files(self) -> list[str]:
        try:
            repo = gitops.find_repo(self.settings.root)
            if repo is None:
                return []
            out = gitops._ok(["status", "--porcelain", "--untracked-files=all"], repo.toplevel) or ""
            return [ln[3:].strip().strip('"') for ln in out.splitlines() if ln.strip()]
        except Exception:  # noqa: BLE001
            return []

    def _save_autosync(self) -> None:
        if getattr(self, "_loading_autosync", False):
            return
        on = {m for m, w in (("pass", self.on_pass), ("check", self.on_check), ("save", self.on_save), ("watch", self.on_watch)) if w.isChecked()}
        if not on:
            on = {"pass"}
        self.sync_on_close.setVisible(self.on_watch.isChecked())
        service.set_env_values(
            self.config_dir,
            SWEA_AUTO_PUSH="1" if self.auto_push.isChecked() else "0",
            SWEA_AUTO_PUSH_SCOPE="root" if self.scope_root.isChecked() else "problem",
            SWEA_AUTO_PUSH_ON=",".join(sorted(on)),
        )
        self.settings_changed.emit()

    def _sync_now_clicked(self) -> None:
        if self.settings is None or self._git_worker is not None:
            return
        self.sync_now_btn.setEnabled(False)
        self.sync_now_btn.setText("동기화 중…")
        self._git_worker = FuncWorker(lambda: service.sync_now(self.settings, reason="manual"), self)
        self._git_worker.finished_ok.connect(self._on_sync_now)
        self._git_worker.failed.connect(lambda t, h, d: self.banner.show_message("error", f"동기화 실패: {t}", h))
        self._git_worker.finished.connect(self._sync_now_cleanup)
        self._git_worker.start()

    def _on_sync_now(self, result) -> None:
        if result is None:
            self.banner.show_message("info", "동기화할 수 없습니다", "git 저장소·origin 을 확인하세요 (README 'GitHub 자동 동기화')")
        else:
            state = "error" if result.failed else "success"
            self.banner.show_message(state, f"동기화: {result.note}", result.output[-400:] if result.output else "")

    def _sync_now_cleanup(self) -> None:
        self._git_worker = None
        self.sync_now_btn.setEnabled(True)
        self.sync_now_btn.setText("지금 동기화")

    def show_first_run(self) -> None:
        self.banner.show_message("info", "처음 실행 — 계정 설정이 필요합니다",
                                 "루트 폴더·ID·비밀번호를 저장하고 로그인 확인까지 하면 바로 쓸 수 있습니다. "
                                 "비밀번호는 Windows 자격 증명 관리자에만 저장됩니다.")
        self.root_edit.setFocus()

    def _browse(self) -> None:
        start = self.root_edit.text() or str(Path.home() / "Desktop")
        path = QFileDialog.getExistingDirectory(self, "풀이 저장소 폴더 선택", start)
        if path:
            self.root_edit.setText(path)
            set_invalid(self.root_edit, False)
            self.root_err.hide()

    def _set_busy(self, busy: bool) -> None:
        for w in (self.save_btn, self.save_only_btn, self.root_edit, self.id_edit, self.pw_edit, self.logout_btn, self.logout_all_btn):
            w.setEnabled(not busy)
        self.save_btn.setText("확인 중…" if busy else "저장 후 로그인 확인")
        self.busy.setVisible(busy)
        self.busy_changed.emit(busy, "로그인 확인 중…" if busy else "")

    # --- 저장 -----------------------------------------------------------------------
    def _validate(self, need_pw: bool) -> tuple[Path, str] | None:
        root = Path(self.root_edit.text().strip()).expanduser()
        user_id = self.id_edit.text().strip()
        ok = True
        if not self.root_edit.text().strip() or not root.is_dir():
            set_invalid(self.root_edit, True)
            self.root_err.setText(f"폴더가 없습니다: {self.root_edit.text().strip() or '(비어 있음)'}")
            self.root_err.show()
            ok = False
        if not user_id:
            set_invalid(self.id_edit, True)
            self.id_err.setText("SWEA 로그인 ID(이메일)를 입력하세요")
            self.id_err.show()
            ok = False
        if need_pw:
            set_invalid(self.pw_edit, True)
            self.pw_err.setText("비밀번호를 입력하세요 (처음 저장할 때 필요)")
            self.pw_err.show()
            ok = False
        if not ok:
            for w in (self.root_edit, self.id_edit, self.pw_edit):
                if w.property("state") == "invalid":
                    w.setFocus()
                    break
            return None
        return root, user_id

    def save(self, check: bool = True) -> None:
        if self._worker is not None:
            return
        password = self.pw_edit.text() or None
        self.pw_edit.clear()  # 화면에서 즉시 제거
        user_id = self.id_edit.text().strip()
        has_saved_pw = False
        if user_id and not password:
            try:
                has_saved_pw = config.has_password(user_id)
            except Exception:  # noqa: BLE001 — keyring 접근 실패는 워커에서 다시 드러난다
                has_saved_pw = False
        v = self._validate(need_pw=not password and not has_saved_pw)
        if v is None:
            password = None
            return
        root, user_id = v
        self.banner.hide()
        if not check:
            try:
                if password:
                    config.save_password(user_id, password)
                password = None
                service.write_env(self.config_dir, root, user_id)
                config.strip_password_from_env_file(self.config_dir)
            except Exception as e:  # noqa: BLE001
                self.banner.show_message("error", f"저장 실패: {e}")
                return
            self.banner.show_message("success", "설정을 저장했습니다")
            self.settings_changed.emit()
            return
        self._worker = LoginWorker(self.config_dir, root, user_id, password, self)
        password = None
        self._worker.progress.connect(self.status_message)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._cleanup)
        self._set_busy(True)
        self._worker.start()

    def _cleanup(self) -> None:
        self._worker = None
        self._set_busy(False)

    def _on_done(self, msg: str) -> None:
        self.banner.show_message("success", msg)
        self.settings_changed.emit()

    def _on_failed(self, title: str, hint: str, detail: str) -> None:
        body = "입력한 설정은 저장됐습니다. ID/비밀번호를 고쳐 다시 확인하세요." + (f"\n{hint}" if hint else "")
        self.banner.show_message("error", title, body)
        self.settings_changed.emit()  # .env 는 저장됐으므로 다시 로드

    # --- 진단 (M6 §3) ---------------------------------------------------------------
    def copy_doctor(self) -> None:
        """doctor.report 를 워커에서 만들어 클립보드로 (네트워크 항목 포함이라 몇 초 걸릴 수 있음)."""
        if self._doctor_worker is not None:
            return
        self.doctor_btn.setEnabled(False)
        self.doctor_btn.setText("수집 중…")
        self._doctor_worker = FuncWorker(lambda: doctor.report(self.config_dir), self)
        self._doctor_worker.finished_ok.connect(self._on_doctor_done)
        self._doctor_worker.failed.connect(lambda t, h, d: self.banner.show_message("error", f"진단 정보 수집 실패: {t}", d))
        self._doctor_worker.finished.connect(self._doctor_cleanup)
        self._doctor_worker.start()

    def _on_doctor_done(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self.status_message.emit("진단 정보를 클립보드에 복사했습니다")
        self.banner.show_message("success", "진단 정보를 클립보드에 복사했습니다 — 이슈에 붙여넣으세요", text)

    def _doctor_cleanup(self) -> None:
        self._doctor_worker = None
        self.doctor_btn.setEnabled(True)
        self.doctor_btn.setText("진단 정보 복사")

    # --- AI 코치 (M17) --------------------------------------------------------------------
    def _ai_engine_changed(self, _idx: int) -> None:
        self._sync_ai_both_ui()
        if self._loading_ai:
            return
        value = str(self.ai_engine.currentData() or "auto")
        service.set_env_values(self.config_dir, SWEA_AI_ENGINE=value)
        self.status_message.emit("AI 엔진 설정을 저장했습니다")
        self.coach_settings_changed.emit()

    def _sync_ai_both_ui(self) -> None:
        """둘 다 모드일 때만 "각각 1번씩 요청" 힌트를 보이고, 감지 상태 보조 문구를 다시 만든다."""
        self.ai_both_hint.setVisible(self.ai_engine.currentData() == "both")
        if self._last_ai_status is not None:
            self._show_ai_status(self._last_ai_status)

    def _ai_number_saved(self, key: str, value: int, attr: str) -> None:
        """오답 기준·복습일 저장 (editingFinished). 바뀌지 않았으면 쓰지 않는다."""
        if self._loading_ai or (self.settings is not None and getattr(self.settings, attr) == value):
            return
        service.set_env_values(self.config_dir, **{key: str(value)})
        self.status_message.emit("AI 코치 설정을 저장했습니다")
        self.coach_settings_changed.emit()

    def _detect_ai(self) -> None:
        """설치된 엔진과 버전 감지 (--version 실행이라 워커에서)."""
        if self._ai_detect_worker is not None:
            return
        self._ai_status_stale = False
        self.ai_status.setText("감지 중…")
        self.ai_detect_btn.setEnabled(False)
        w = FuncWorker(lambda: service.detect_engines(self.settings), self)
        w.finished_ok.connect(self._show_ai_status)
        w.failed.connect(lambda t, _h, _d: self.ai_status.setText(f"감지 실패: {t}"))
        w.finished.connect(self._ai_detect_cleanup)
        self._ai_detect_worker = w
        w.start()

    def _ai_detect_cleanup(self) -> None:
        self._ai_detect_worker = None
        self.ai_detect_btn.setEnabled(True)

    def _show_ai_status(self, status) -> None:
        self._last_ai_status = status
        self._type_models = list(getattr(status, "codex_models", []) or [])
        self._claude_found = any(e.name == "claude" and e.found for e in status.engines)
        self._fill_type_models()  # 유형 분류 모델 콤보: Codex 모델 목록·Claude 감지 결과 반영
        parts = []
        for e in status.engines:
            if not e.found:
                parts.append(f"{e.label} 없음")
            elif e.ok:
                parts.append(f"{e.label} {e.version} 감지됨 ({e.path})")
            else:
                parts.append(f"{e.label} 실행 실패 ({e.path})")
        self.ai_status.setText(" · ".join(parts))
        notes = []
        if status.api_keys:
            notes.append(f"환경변수 {', '.join(status.api_keys)} 가 설정되어 있습니다 — CLI 가 구독 대신 API 과금으로 동작할 수 있습니다 (앱은 지우지 않습니다)")
        if not any(e.found for e in status.engines):
            notes.append(ai_engine.install_hint())
        elif self.ai_engine.currentData() == "both" and not all(e.found for e in status.engines):
            notes.append("둘 다 모드는 설치된 쪽만 실행합니다")
        self.ai_note.setText("\n".join(notes))
        self.ai_note.setVisible(bool(notes))

    def _ai_ping(self) -> None:
        """[연결 테스트]: 고정 문장 1건. 실패하면 실행 명령줄(프롬프트 제외)과 stderr 끝부분을 그대로 보여준다."""
        if self._ai_ping_worker is not None:
            return
        if self.settings is None:
            self.banner.show_message("warning", "설정을 먼저 저장하세요", "루트 폴더·SWEA ID·비밀번호를 저장한 뒤 테스트할 수 있습니다")
            return
        try:
            sel = service.resolve_engines(self.settings)
        except AiError as e:
            self.banner.show_message("warning", "AI 엔진을 찾지 못했습니다", e.hint or str(e))
            return
        need = [e for e in sel.engines if not has_consent(self.qs, e.name)]  # 미동의 엔진을 한 다이얼로그에 모은다
        if need and not ask_consent(self, [e.label for e in need], ping=True, dual=len(sel.engines) >= 2):
            return  # 테스트 문장만 보내는 동의라 엔진 동의로는 저장하지 않는다 (코드 전송 동의는 첫 코치 사용 때)
        w = CoachWorker(self.settings, "ping", parent=self)
        w.finished_ok.connect(self._on_ping_done)
        w.ai_failed.connect(lambda _c, title, hint: self.banner.show_message("error", title, hint))
        w.failed.connect(lambda title, hint, detail: self.banner.show_message("error", title, hint or detail[-400:]))
        w.finished.connect(self._ping_cleanup)
        self._ai_ping_worker = w
        self.ai_test_btn.setEnabled(False)
        self.ai_test_btn.setText("테스트 중…")
        self.busy.setVisible(True)
        self.banner.hide()
        w.start()

    def _ping_cleanup(self) -> None:
        self._ai_ping_worker = None
        self.ai_test_btn.setEnabled(True)
        self.ai_test_btn.setText("연결 테스트")
        self.busy.setVisible(False)

    def _on_ping_done(self, result) -> None:
        """연결 테스트 결과 배너. 단일 모드는 기존 형식, 둘 다 모드는 엔진별 성공/실패를 나열한다 (전부 성공 success · 일부 실패 warning · 전부 실패 error)."""
        if result.cancelled:
            self.banner.show_message("info", "연결 테스트를 취소했습니다")
            return
        oks = [f"{o.label} 연결됨 ({o.answer.elapsed:.1f}초)" for o in result.succeeded]
        fails = [o for o in result.outcomes if o.answer is None]
        details = []
        for o in fails:
            f = o.failure
            hint = f.hint or ""
            if f.stderr and f.stderr not in hint:
                hint = f"{hint}\n\n{f.stderr[-ai_engine.STDERR_TAIL:]}".strip()
            details.append(f"{o.label}: {f.title}" + (f"\n{hint}" if hint else ""))
        single = len(result.outcomes) == 1
        if not fails:
            body = f"응답: {result.outcomes[0].answer.markdown[:80]}" if single else ""
            self.banner.show_message("success", " · ".join(oks), body)
        elif not oks:
            if single:
                self.banner.show_message("error", fails[0].failure.title, fails[0].failure.hint)
            else:
                self.banner.show_message("error", "두 엔진 모두 연결하지 못했습니다", "\n\n".join(details))
        else:
            self.banner.show_message("warning", " · ".join(oks + [f"{o.label} 실패" for o in fails]), "\n\n".join(details))

    def _reset_ai_consent(self) -> None:
        reset_consents(self.qs)
        self.banner.show_message("success", "AI 전송 동의를 초기화했습니다", "다음에 AI 코치를 쓸 때 다시 확인합니다")

    def _growth_toggled(self, key: str, on: bool) -> None:
        """성장 기록 / 주간 코멘트 체크박스: 저장 즉시 .env (SWEA_GROWTH, SWEA_GROWTH_COMMENT). 성장 기록이 꺼지면 코멘트 옵션은 비활성."""
        if key == "SWEA_GROWTH":
            self.growth_comment.setEnabled(on)
            self.heat_sync.setEnabled(on)
        if key in ("SWEA_GROWTH", "SWEA_RECOMMEND", "SWEA_RECOMMEND_AI"):
            self._sync_recommend_enabled()
        if self._loading_ai:
            return
        service.set_env_values(self.config_dir, **{key: "1" if on else "0"})
        self.status_message.emit("성장 기록 설정을 저장했습니다")
        self.coach_settings_changed.emit()

    def _sync_recommend_enabled(self) -> None:
        """오늘의 추천 토글: 성장 기록이 꺼지면 둘 다 비활성, 추천이 꺼지면 AI 약점 분석만 비활성 (M24)."""
        growth_on = self.growth_enabled.isChecked()
        self.recommend_enabled.setEnabled(growth_on)
        ai_on = growth_on and self.recommend_enabled.isChecked() and self.recommend_ai.isChecked()
        self.recommend_ai.setEnabled(growth_on and self.recommend_enabled.isChecked())
        self.type_bg.setEnabled(ai_on)  # 백그라운드 분류는 풀이 유형 분류(AI 분석)가 켜져 있을 때만
        self.type_model.setEnabled(ai_on)

    def _fill_type_models(self) -> None:
        """유형 분류 모델 콤보: 자동 · Codex 가 캐시한 모델 · (Claude 가 감지되면) Claude Haiku. 저장된 값이 목록에 없으면 그 값도 남긴다. 저장 시그널은 막는다."""
        saved = getattr(self, "_type_model_saved", ai_models.AUTO) or ai_models.AUTO
        self.type_model.blockSignals(True)
        self.type_model.clear()
        for value, text in ai_models.options(self._type_models, claude_found=self._claude_found, current=saved):
            self.type_model.addItem(text, value)
        self.type_model.setCurrentIndex(max(0, self.type_model.findData(saved)))
        self.type_model.blockSignals(False)

    def _type_model_changed(self, _idx: int) -> None:
        value = str(self.type_model.currentData() or ai_models.AUTO)
        self._type_model_saved = value
        if self._loading_ai:
            return
        service.set_env_values(self.config_dir, SWEA_TYPE_MODEL=value)
        self.status_message.emit("유형 분류 모델 설정을 저장했습니다")
        self.coach_settings_changed.emit()

    def set_type_progress(self, done: int, total: int, capped: str = "") -> None:
        """"풀이 유형 분류 312 / 926" (+ 상한 안내). 배경 분류 신호와 페이지가 열릴 때 읽은 값이 함께 쓴다."""
        text = f"풀이 유형 분류 {done:,} / {total:,}" if total else "풀이 유형 분류: 문제 목록을 받으면 시작해요"
        if total and capped == "day":
            text += " · 오늘 분류 한도 도달 — 내일 이어서"
        elif total and capped == "hour":
            text += " · 이번 시간 분류 한도 도달 — 곧 이어서"
        self.type_progress.setText(text)

    def _load_type_status(self) -> None:
        """분류 진행도를 워커에서 읽는다 (캐시·카탈로그 파일). 페이지가 보일 때."""
        if self._type_worker is not None or self.settings is None:
            return
        s = self.settings
        w = FuncWorker(lambda: service.type_status(s), self)
        w.finished_ok.connect(lambda st: self.set_type_progress(st.done, st.total, st.capped))
        w.finished.connect(self._type_worker_cleanup)
        self._type_worker = w
        w.start()

    def _type_worker_cleanup(self) -> None:
        self._type_worker = None

    def _load_heat_sync(self, settings, values: dict) -> None:
        """잔디 동기화 토글 표시: 명시값(SWEA_SOLVED_SYNC) 우선, 비어 있으면 자동 기본값 (루트가 git 저장소+원격이면 켜짐). 저장 시그널은 막는다."""
        explicit = settings.solved_sync if settings else config._tristate_setting("SWEA_SOLVED_SYNC", values.get("SWEA_SOLVED_SYNC") or "")
        repo_ok = bool(settings) and solved_sync.auto_default(settings)
        on = explicit if explicit is not None else repo_ok
        self.heat_sync.blockSignals(True)
        self.heat_sync.setChecked(bool(on))
        self.heat_sync.blockSignals(False)
        self.heat_sync.setEnabled(self.growth_enabled.isChecked())
        note = ""
        if settings is not None:
            if not repo_ok:
                note = "풀이 폴더가 git 저장소가 아니거나 원격(origin)이 없어 아직 올릴 곳이 없습니다 — 'GitHub 연동'을 먼저 해 주세요. (켜 두면 로컬에만 기기 파일이 만들어집니다)"
            else:
                note = solved_sync.ignored_note(settings)
        self.heat_sync_note.setText(note)
        self.heat_sync_note.setVisible(bool(note))

    def _heat_sync_toggled(self, on: bool) -> None:
        """잔디 동기화 토글: 저장 즉시 .env (SWEA_SOLVED_SYNC=1|0). 켜면 기존 로컬 기록은 다음 잔디 갱신 때 기기 파일로 옮겨진다."""
        if self._loading_ai:
            return
        service.set_env_values(self.config_dir, SWEA_SOLVED_SYNC="1" if on else "0")
        solved_sync.reset_caches()
        self.status_message.emit("잔디 기록 동기화 설정을 저장했습니다")
        self.coach_settings_changed.emit()

    def _read_heat_setting(self) -> tuple[str, str]:
        """QSettings growth/heat_color → (mode, hex). 키 없음·"follow"·쓰레기 값 = follow (hex 는 마지막 고정색 후보로 기본 초록)."""
        kind, hexv = solved.heat_base(self.qs.value(solved.HEAT_COLOR_KEY, solved.HEAT_FOLLOW))
        return ("fixed", hexv) if kind == "fixed" and hexv else ("follow", solved.DEFAULT_HEAT_COLOR)

    def _set_heat_color(self, value: str) -> None:
        """풀이 잔디 고정색 저장 (QSettings growth/heat_color = #RRGGBB) + 즉시 반영."""
        self.heat_color = solved.parse_hex(value)
        self.heat_mode = "fixed"
        self.qs.setValue(solved.HEAT_COLOR_KEY, self.heat_color)
        self._paint_heat_buttons()
        self.heat_color_changed.emit()

    def _set_heat_follow(self) -> None:
        """테마 색 따르기로 복귀 (QSettings growth/heat_color = "follow")."""
        self.heat_mode = "follow"
        self.qs.setValue(solved.HEAT_COLOR_KEY, solved.HEAT_FOLLOW)
        self._paint_heat_buttons()
        self.heat_color_changed.emit()

    def _toggle_heat_picker(self) -> None:
        opening = not self.heat_picker_box.is_open()
        if opening:
            self.heat_picker.set_color(self.heat_color if self.heat_mode == "fixed" else tokens.current().primary)
        self._paint_heat_buttons()  # 칩 체크 토글을 실제 상태로 되돌린다
        self.heat_picker_box.set_open(opening)

    def _set_theme(self, key: str) -> None:
        """테마 칩 선택: 저장하고 메인에 알린다 (재적용은 MainWindow.apply_appearance)."""
        theme = tokens.get_theme(key)
        self.qs.setValue(tokens.THEME_SETTING_KEY, theme.key)
        self.theme_changed.emit(theme.key)
        self.appearance_changed.emit(self.mode_seg.value(), theme.key)
        self.status_message.emit(f"테마를 바꿨습니다 — {theme.label}")

    def _set_color_mode(self, mode: str) -> None:
        """화면 모드 세그먼트 선택: 저장하고 메인에 알린다 (즉시 적용, 재시작 불필요)."""
        mode = tokens.normalize_color_mode(mode)
        self.qs.setValue(tokens.COLOR_MODE_SETTING_KEY, mode)
        self.appearance_changed.emit(mode, tokens.get_theme(str(self.qs.value(tokens.THEME_SETTING_KEY, tokens.DEFAULT_THEME))).key)
        label = {"light": "라이트", "dark": "다크", "system": "시스템 따르기"}[mode]
        self.status_message.emit(f"화면 모드를 바꿨습니다 — {label}")

    def _reduce_motion_toggled(self, on: bool) -> None:
        """동작 줄이기: 이후 모든 애니메이션이 즉시 최종 상태가 된다 (QSettings ui/reduce_motion). OS 설정이 꺼져 있으면 이 값과 무관하게 항상 꺼짐."""
        motion.set_user_reduce(on)
        self.qs.setValue(REDUCE_MOTION_KEY, on)
        self.status_message.emit("동작 줄이기를 켰습니다" if on else "동작 줄이기를 껐습니다")

    def _paint_heat_buttons(self) -> None:
        """잔디 색 칩 선택 표시: 따르기 / 프리셋 / 직접 고른 색 중 하나만 선택. 칩 색은 현재 모드 보정 후 색(툴팁·접근성에는 저장 hex)."""
        dark = tokens.is_dark()
        follow = self.heat_mode == "follow"
        self.heat_follow_chip.setChecked(follow)
        for hexv, b in self.heat_buttons.items():
            b.set_color(hexv, solved.adjust_for_mode(hexv, dark))
            b.setChecked(not follow and hexv == self.heat_color)
        custom = not follow and self.heat_color not in self.heat_buttons
        if custom:
            self.heat_custom_btn.set_color(self.heat_color, solved.adjust_for_mode(self.heat_color, dark))
            self.heat_custom_btn.setToolTip(f"직접 고른 색 {self.heat_color} — 누르면 다시 고릅니다")
        else:
            self.heat_custom_btn.set_color(None)
            self.heat_custom_btn.setToolTip("원하는 색을 직접 고릅니다")
        self.heat_custom_btn.setChecked(custom)
        base = tokens.current().primary if follow else solved.adjust_for_mode(self.heat_color, dark)
        from ..growth_widgets import heat_level_colors

        self.heat_picker.set_levels(heat_level_colors(base))

    def _clear_growth(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, "성장 기록 지우기", "성장 리포트·분류 기록·풀이 잔디가 삭제됩니다 (오늘의 추천 기록 포함).\nAI 응답 캐시·복습 일정과 풀이 파일은 건드리지 않습니다.\n풀이 저장소에 올라간 잔디 기록(.swea-fetch/solved)도 그대로라, 동기화가 켜져 있으면 다시 표시됩니다.", parent=self)
        delete = box.addButton("지우기", QMessageBox.ButtonRole.DestructiveRole)
        set_class(delete, "danger")
        cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        n = service.clear_growth(self.config_dir)
        self.banner.show_message("success", "성장 기록을 지웠습니다", f"{n}개 파일 삭제" if n else "지울 항목 없음")
        self.coach_settings_changed.emit()

    def _clear_ai_records(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, "AI 기록 지우기", "AI 응답 캐시·오답 횟수·복습 일정·성장 기록(분류·리포트·풀이 잔디 포함)이 모두 지워집니다.\n풀이 파일은 건드리지 않습니다.", parent=self)
        delete = box.addButton("지우기", QMessageBox.ButtonRole.DestructiveRole)
        set_class(delete, "danger")
        cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        n = service.clear_coach(self.config_dir)
        self.banner.show_message("success", "AI 기록을 지웠습니다", f"{n}개 파일 삭제" if n else "지울 항목 없음")
        self.coach_settings_changed.emit()

    # --- 삭제 -----------------------------------------------------------------------
    def _cache_toggled(self, on: bool) -> None:
        self.qs.setValue("problem/cache_enabled", on)
        self.cache_settings_changed.emit()

    def _clear_cache(self) -> None:
        """앱 캐시(config_dir/cache/statements)의 지문을 모두 지운다. 풀이 폴더는 건드리지 않는다."""
        n = content_cache.clear(self.config_dir / config.CACHE_DIR_NAME)
        self.banner.show_message("success", "지문 캐시를 지웠습니다", f"{n}건 삭제" if n else "지울 항목 없음")
        self.status_message.emit("지문 캐시를 지웠습니다")

    def _logout(self, all_: bool) -> None:
        if all_:
            box = QMessageBox(QMessageBox.Icon.Warning, "계정 정보 삭제",
                              ".env 와 Windows 자격 증명 관리자의 비밀번호가 삭제됩니다.\n다시 쓰려면 설정을 처음부터 입력해야 합니다.", parent=self)
            delete = box.addButton("삭제", QMessageBox.ButtonRole.DestructiveRole)
            set_class(delete, "danger")
            cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel)
            box.setEscapeButton(cancel)
            box.exec()
            if box.clickedButton() is not delete:
                return
        try:
            removed = service.logout(self.config_dir, all_=all_)
        except Exception as e:  # noqa: BLE001
            self.banner.show_message("error", f"삭제 중 오류: {e}")
            return
        if all_:
            self.root_edit.clear()
            self.id_edit.clear()
            self.pw_edit.clear()
            self.banner.show_message("info", "계정 정보를 삭제했습니다. 다시 쓰려면 설정을 입력하세요", ", ".join(removed))
        else:
            self.status_message.emit("세션을 삭제했습니다")
            self.banner.show_message("success", "세션을 삭제했습니다", ", ".join(removed) if removed else "삭제할 항목 없음")
        self.settings_changed.emit()
