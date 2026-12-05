"""Assembles one Verdell instance over a data directory."""

from __future__ import annotations

import logging
from pathlib import Path

from .application.concepts import ConceptStore
from .application.conversations import ConversationStore
from .application.councils import CouncilService
from .application.product import ProductService
from .application.proposals import ProposalStore
from .application.settings import SettingsService
from .artifacts.capture import ArtifactTools
from .artifacts.content_store import ContentStore
from .artifacts.ledger import ArtifactLedger
from .attention import AttentionStore
from .canon import CanonStore
from .collective import MemberStore
from .crafts.studio import StudioCrafts
from .crafts.godot_gameplay.service import GameplayEngineer
from .crafts.registry import CraftBackings
from .context import ContextResolver, NeedleSource
from .grading.loop import ReviewLoop
from .grading.reviewer import Reviewer
from .executions import ExecutionStore
from .godot import GodotService
from .unreal import UnrealService
from .usage import UsageService
from .brain.service import ProjectBrain
from .evidence import EvidenceStore
from .lab.service import LabService
from .interaction import InteractionSettings
from .steering.focus import Focus
from .steering.engine import NullDecisions
from .steering.outcomes import RouteOutcomes
from .handoff import HandoffService
from .orchestration import ExecutionRunner
from .projects import ProjectStore
from .providers import ProviderStore
from .review import ReviewService
from .routing import RouteResolver, RouteStore
from .runtime.cli_backend import VerdellRuntime
from .schedules import ScheduleService
from .secrets import SecretStore
from .settings_store import SettingsStore
from .storage import Database
from .materials.service import MaterialService
from .screen import ScreenGuard
from .studio_tools import StudioTools
from .vision import LookService
from .work import WorkService
from .workbench import WorkbenchStore

log = logging.getLogger("verdell.app")


class VerdellApp:
    def __init__(self, data_dir: Path, *, hermes_home: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.data_dir / "verdell.db")
        self.members = MemberStore(self.db)
        self.projects = ProjectStore(self.db, self.data_dir / "workspaces")
        self.routes = RouteStore(self.db)
        self.providers = ProviderStore(self.db)
        self.settings = SettingsStore(self.db)
        self.secrets = SecretStore()
        self.secrets.load_into()
        self.executions = ExecutionStore(self.db)
        # No fast decision provider: every named judgment defers, so each caller's own rule answers.
        self.decisions = NullDecisions()
        self.interaction = InteractionSettings(self.settings)
        self.route_outcomes = RouteOutcomes(self.db)
        # Provider resilience: failure facts, provider health, fallback preferences and candidates (resilience/).
        from .resilience import Resilience
        self.resilience = Resilience(self)
        self.ledger = ArtifactLedger(self.db, ContentStore(self.data_dir / "content"))
        self.review = ReviewService(self.db, self.ledger)
        self.handoffs = HandoffService(self.db, ledger=self.ledger, executions=self.executions, projects=self.projects)
        self.canon = CanonStore(self.db)
        self.context = ContextResolver(NeedleSource(self.data_dir / "needle", self.members, self.projects, self.ledger,
                                                    self.handoffs, self.canon),
                                       members=self.members, projects=self.projects, handoffs=self.handoffs)
        self.backend = VerdellRuntime(hermes_home or self.data_dir / "hermes")
        self.route_resolver = RouteResolver(
            self.routes, runtime_supports=self.backend.supports_route,
            runtime_base_url=self.backend.default_base_url, runtime_secret=self.backend.runtime_secret,
            provider_enabled=self._provider_enabled, model_allowed=self._model_allowed)
        self.artifact_tools = ArtifactTools(ledger=self.ledger, executions=self.executions, review=self.review,
                                            write_tools=self.backend.write_tools())
        self.grading = Reviewer(self)
        self.review_loop = ReviewLoop(self)
        self.attention = AttentionStore(self.db)
        self.runner = ExecutionRunner(self)
        self.conversations = ConversationStore(self.db)
        self.proposals = ProposalStore(self.db)
        self.concepts = ConceptStore(self.db)
        self.workbench = WorkbenchStore(self.db)
        self.product_settings = SettingsService(self)
        self.work = WorkService(self)
        self.schedules = ScheduleService(self)
        self.crafts = CraftBackings(self.db)
        self.gameplay = GameplayEngineer(self, self.db)
        self.look = LookService(self)
        self.godot = GodotService(self)
        self.unreal = UnrealService(self)
        self.studio_crafts = StudioCrafts(self)
        self.usage = UsageService(self)
        self.studio_tools = StudioTools(self)
        self.product = ProductService(self, self.conversations, self.proposals)
        self.councils = CouncilService(self)
        self.evidence = EvidenceStore(self.db)
        self.brain = ProjectBrain(self)
        self.materials = MaterialService(self)
        self.screen = ScreenGuard(self)
        # Consolidation hears from every system a project is worked in.
        self.brain.contribute("collective", self.product._session_context)
        self.lab = LabService(self)
        self.focus = Focus(self, self.decisions)
        from .history.service import TimeMachine
        #: Project Time Machine: how each project got here, from its own records (history/).
        self.history = TimeMachine(self)
        from .home import HomeIntent, HomeService
        #: Verdell Home: what matters now across projects, and the one input that is not tied to a project (home/).
        self.home = HomeService(self)
        self.home_intent = HomeIntent(self, self.home)
        from .unattended import Unattended
        #: Scheduled and unattended project work: what Chris asked for later, and when it fires (unattended/).
        self.unattended = Unattended(self)
        # Whatever a piece of work opened on Chris's screen is closed when it finishes.
        self.runner.on_finished(self._settle_screen)
        self._runtime_started = False

    # ── services the runtime bridge calls ────────────────────────────────────
    def tool_handler(self, tool_name: str):
        return self.studio_tools.handler(tool_name)

    def access_requested(self, binding, **kwargs) -> None:
        self.work.access_requested(binding, **kwargs)

    def approval_requested(self, binding, **kwargs) -> None:
        self.work.approval_requested(binding, **kwargs)

    def _settle_screen(self, running, outcome) -> None:
        try:
            record = self.executions.get(running.execution_id)
            self.screen.settle(record.id, since=record.created_at, folders=[record.workspace])
        except Exception:
            pass

    def guard_tool(self, binding, tool_name: str, args: dict, *, command_arg: str | None = None) -> str | None:
        return self.screen.check(binding, tool_name, args, command_arg=command_arg)

    # ── policy hooks for the route resolver ──────────────────────────────────
    def _provider_enabled(self, route, account: str = "") -> str | None:
        ident = account or route.account or route.provider
        rec = self.providers.get(ident)
        if rec is not None and not rec.enabled:
            return f"{rec.label} is switched off"
        return None

    def _model_allowed(self, route, account: str = "") -> str | None:
        from .codex_models import availability_of, is_codex_account
        ident = account or route.account or route.provider
        rec = self.providers.get(ident)
        family = rec.family if rec is not None else ""
        if not is_codex_account(ident, family=family, provider=route.provider):
            return None
        model = (route.model or "").strip()
        if not model:
            return None
        state, reason = availability_of(model, environ=self.secrets._environ)
        if state == "unavailable":
            return reason or f"{model} is not available on this Codex account"
        return None

    # ── runtime ──────────────────────────────────────────────────────────────
    def start_runtime(self) -> "VerdellApp":
        self.backend.configure(mcp_servers=self.product_settings.mcp_server_configs(),
                               vision_models=self.product_settings.vision_models())
        if not self._runtime_started:
            self._runtime_started = True
            self.backend.on_completion(self.work.completion)
            try:
                self.work.recover()
            except Exception:
                log.exception("restart recovery failed")
            try:
                self.product.crystallizer.recover()
            except Exception:
                log.exception("crystallization recovery failed")
            try:
                self.product.concepting.recover()
            except Exception:
                log.exception("concepting recovery failed")
        return self

    def start_services(self, url: str) -> "VerdellApp":
        """Long-lived process duties: scheduling, integrations, skills. Only the served application runs these."""
        self.backend.publish_endpoint(url)
        self.backend.sync_skills()
        self.backend.connect_mcp_in_background()
        self.backend.start_scheduler()
        # Project intents that run later or on a condition (Verdell's own ticker; Hermes cron keeps member schedules).
        self.unattended.start()
        return self
