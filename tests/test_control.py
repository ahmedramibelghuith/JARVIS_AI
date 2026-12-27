import pytest

from jarvis.control import MAX_STEPS, ComputerControl, understand
from jarvis.desktop import DesktopError, Element, Screen, find_app, parse_keys

ITEMS = ("Save", "Send", "Supprimer", "", "Buy now")
APPS = [
    ("Calculatrice", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    ("Bloc-notes", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
    ("Google Chrome", "Chrome"),
    ("Google Chrome Beta", "ChromeBeta"),
    ("Paramètres", "windows.immersivecontrolpanel"),
]


class FakeDesktop:
    def __init__(self, app="Mail"):
        elements = [Element(i, "button", name) for i, name in enumerate(ITEMS, 1)]
        elements.append(Element(6, "text field", "Message"))
        elements.append(Element(7, "text field", "Password", password=True))
        self.screen = Screen(1, "Inbox", app, tuple(elements))
        self.done = []

    async def read(self):
        return self.screen

    def __getattr__(self, name):
        async def act(*args):
            self.done.append((name, *(a for a in args if not isinstance(a, Screen))))
            return self.screen

        return act


class User:
    """Answers questions from a script, and records them."""

    def __init__(self, *answers):
        self.answers, self.questions = list(answers), []

    async def __call__(self, question):
        self.questions.append(question)
        return self.answers.pop(0)


def setup(app="Mail"):
    desktop = FakeDesktop(app)
    control = ComputerControl(desktop, show=lambda _: None)
    actions = {tool.name: getattr(control, f"_{tool.name}") for tool in control.tools()}

    async def do(name, user, **arguments):
        return await control.run(actions[name], arguments, user)

    return desktop, control, do


async def test_one_yes_covers_ordinary_actions_in_that_app():
    desktop, _, do = setup()
    user = User("Yes.")
    await do("click", user, number=1)
    await do("type_text", user, text="hello", number=6)
    await do("press_keys", user, keys="Ctrl+S")
    assert len(user.questions) == 1 and "Mail" in user.questions[0]
    assert [d[0] for d in desktop.done] == ["click", "type_text", "press_keys"]


@pytest.mark.parametrize("number", [2, 3, 4, 5])
async def test_risky_buttons_ask_every_time_even_in_an_approved_app(number):
    desktop, _, do = setup()
    user = User("yes", "yes", "no")
    await do("click", user, number=1)
    await do("click", user, number=number)
    result = await do("click", user, number=number)
    assert len(user.questions) == 3 and "said no" in result
    assert len(desktop.done) == 2


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("type_text", {"text": "hi", "press_enter": True}),
        ("type_text", {"text": "hi\n"}),
        ("press_keys", {"keys": "enter"}),
        ("press_keys", {"keys": "space"}),
        ("press_keys", {"keys": "win+r"}),
        ("press_keys", {"keys": "alt+f4"}),
        ("press_keys", {"keys": "shift+delete"}),
    ],
)
async def test_risky_keys_ask_every_time(name, arguments):
    desktop, _, do = setup()
    user = User("yes", "", "")
    await do("click", user, number=1)
    result = await do(name, user, **arguments)
    assert len(user.questions) == 2 and "did not answer" in result
    assert len(desktop.done) == 1


async def test_everything_asks_every_time_in_a_terminal():
    desktop, _, do = setup("Windowsterminal")
    user = User("yes", "yes", "no")
    await do("type_text", user, text="dir")
    await do("press_keys", user, keys="ctrl+v")
    await do("click", user, number=1)
    assert len(user.questions) == 3 and len(desktop.done) == 2


async def test_other_answers_do_nothing_and_reach_the_model():
    desktop, _, do = setup()
    result = await do("click", User("Yes, but open the other one."), number=2)
    assert desktop.done == [] and "open the other one" in result


async def test_websites_ask_once_per_site_after_reading_a_screen():
    desktop, _, do = setup()
    user = User("yes", "no")
    await do("open_website", user, url="example.com")
    assert user.questions == []
    await do("open_website", user, url="https://a.example/?q=1")
    await do("open_website", user, url="https://a.example/?q=2")
    await do("open_website", user, url="https://b.example/?secret=x")
    assert user.questions == ["Shall I open a.example?", "Shall I open b.example?"]
    assert [d[1] for d in desktop.done] == [
        "https://example.com", "https://a.example/?q=1", "https://a.example/?q=2",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "url", ["file:///C:/x.exe", "javascript://x", "https://", "https://a@b.example", 'https://a.example/" x']
)
async def test_only_web_addresses_are_opened(url):
    desktop, _, do = setup()
    assert "did not work" in await do("open_website", User(), url=url)
    assert desktop.done == []


async def test_passwords_are_never_typed_or_shown():
    desktop, _, do = setup()
    assert "password" in await do("type_text", User(), text="x", number=7)
    assert desktop.done == []
    secret = Screen(1, "t", "a", (Element(1, "text field", "PIN", password=True, value="1234"),))
    assert "1234" not in secret.describe()


async def test_steps_are_limited_until_the_user_speaks():
    desktop, control, do = setup()
    for _ in range(MAX_STEPS + 3):
        result = await do("scroll", User(), direction="down")
    assert "Too many steps" in result and len(desktop.done) == MAX_STEPS
    control.new_request()
    await do("scroll", User(), direction="down")
    assert len(desktop.done) == MAX_STEPS + 1


async def test_bad_arguments_are_reported():
    _, _, do = setup()
    assert "no item 99" in await do("click", User(), number=99)
    assert "arguments were wrong" in await do("click", User(), wrong=1)
    assert "Unknown keys" in await do("press_keys", User(), keys="hyper+q")


@pytest.mark.parametrize(
    "text, meaning",
    [
        ("Yes.", True), ("Yes, go ahead", True), ("Oui, vas-y !", True), ("D’accord.", True),
        ("No.", False), ("No, don't.", False), ("Non merci", False), ("Stop!", False),
        ("Yes, but not that", None), ("Don't do it", None), ("yes no", None), ("", None),
        ("Yesterday", None), ("Thank you", None),
    ],
)  # fmt: skip
def test_answers(text, meaning):
    assert understand(text) is meaning


@pytest.mark.parametrize(
    "spoken, found",
    [
        ("calculator", "Calculatrice"), ("Notepad", "Bloc-notes"), ("chrome", "Google Chrome"),
        ("parametres", "Paramètres"), ("photoshop", None), ("", None),
    ],
)  # fmt: skip
def test_apps_are_found_in_either_language(spoken, found):
    app = find_app(spoken, APPS)
    assert (app and app[0]) == found


def test_keys():
    assert parse_keys("Shift + Ctrl + T") == (["ctrl", "shift"], "t")
    assert parse_keys("Escape") == ([], "esc")
    for bad in ("", "ctrl+", "a+b", "ctrl+banana"):
        with pytest.raises(DesktopError):
            parse_keys(bad)
