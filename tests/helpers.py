import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
TMP = tempfile.mkdtemp(prefix="mavi_test_")
os.environ["MAVI_DATA_DIR"] = TMP

from mavi.common import Config            # noqa: E402
from mavi.core import MaviCore, UIBridge   # noqa: E402
from mavi.memory import ConversationMemory   # noqa: E402


class FakeUI(UIBridge):
    def __init__(self):
        self.log, self.answers, self.prompts, self.states = [], [], [], []

    def confirm(self, title, message):
        self.prompts.append((title, message))
        return self.answers.pop(0) if self.answers else False

    def show(self, kind, text):
        self.log.append((kind, text))

    def set_state(self, state):
        self.states.append(state)


class FakeAI:
    """Stands in for the real AIClient where a test needs to see what would be sent."""
    def __init__(self, reply="ok", cloud=True, vision=False, vision_ok=True):
        self.reply, self.cloud, self.vision, self.vision_ok = reply, cloud, vision, vision_ok
        self.calls = []

    def ask(self, text, images=None, context=None, **kw):
        self.calls.append(dict(text=text, images=images, context=context, **kw))
        return self.reply, ""

    def vision_available(self): return self.vision
    def vision_is_cloud(self): return self.cloud
    def vision_target(self): return "FakeCloud"
    def text_is_cloud(self): return self.cloud
    def vision_support(self, cloud): return self.vision_ok, "fake"
    def _providers(self, vision=False): return []


def make_core(**cfg_over):
    cfg = Config(load=False)
    cfg.projects_root = os.path.join(TMP, "Desktop")
    os.makedirs(cfg.projects_root, exist_ok=True)
    cfg.planner_use_llm = False
    for k, v in cfg_over.items():
        setattr(cfg, k, v)
    ui = FakeUI()
    core = MaviCore(cfg, ui, memory=ConversationMemory(os.path.join(tempfile.mkdtemp(prefix="mavi_mem_"), "memory.db"),
                                                       enabled=cfg.memory_enabled))
    return core, ui
