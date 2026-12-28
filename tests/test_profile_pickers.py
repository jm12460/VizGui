"""Picking who's watching, on the phone page and in the desktop interface."""
import pytest
from PySide6.QtCore import QObject, QSettings
from PySide6.QtWidgets import QApplication

from vizgui.qmlbridge.app import QmlInterface
from vizgui.qmlbridge.people import PeopleModel, rows
from test_phone_connection import run
from test_qml_interface import FakeBackend, settle

ANN = {"id": "main", "name": "Ann", "color": "#4f8cff"}
BOB = {"id": "b0b", "name": "Bob", "color": "#ff6b8b"}


# ── the phone page ─────────────────────────────────────────────────────────

def page(body, who=""):
    run("""
const ANN={id:'main',name:'Ann',color:'#4f8cff'}, BOB={id:'b0b',name:'Bob',color:'#ff6b8b'};
const h=load({token:'t'%s}); const S=h.server.status;
const people=async(list)=>{h.server.status=Object.assign({},S,{profiles:list}); await h.advance(1500);};
const who=()=>h.calls[h.calls.length-1].opts.headers['X-Viz-Profile'];
const find=(el,text)=>{const all=e=>[e,...e.children.flatMap(all)];return all(el).find(e=>e.tagName==='button'&&e.textContent.includes(text));};
const inputs=()=>{const all=e=>[e,...e.children.flatMap(all)];return all(h.$('people')).filter(e=>e.tagName==='input');};
await h.advance(0);
""" % (f",store:{{vizwho:'{who}'}}" if who else "") + body)


def test_nothing_shows_with_one_person_or_an_older_server():
    page("""
await people([]);
assert.equal(h.shown('who'),false); assert.equal(h.shown('whobox'),false); assert.equal(who(),undefined);
assert.equal(h.$('peoplerow').style.display,'');
await people(undefined);
assert.equal(h.$('peoplerow').style.display,'none');
""")


def test_it_asks_once_and_remembers():
    page("""
await people([ANN,BOB]);
assert.ok(h.shown('whobox')); assert.equal(h.shown('who'),false);
find(h.$('wholist'),'Bob').click(); await h.advance(1500);
assert.equal(h.shown('whobox'),false); assert.ok(h.shown('who')); assert.equal(h.$('who').textContent,'B');
assert.equal(who(),'b0b'); assert.equal(h.store.get('vizwho'),'b0b');
await people([ANN,Object.assign({},BOB,{name:'Rob'})]);
assert.equal(h.shown('whobox'),false); assert.equal(h.$('who').textContent,'R');
""")


def test_someone_who_was_removed_is_asked_again():
    page("""
assert.equal(who(),'b0b');
await people([ANN,{id:'e1',name:'Eve',color:'#35c48d'}]);
assert.ok(h.shown('whobox'));
await people([]);                                   // only one left: nothing to ask
assert.equal(h.shown('whobox'),false);
""", who="b0b")


def test_switching_shows_the_other_persons_library():
    page("""
await people([ANN,BOB]); h.run("tab('library')"); await h.advance(100);
h.run('openWho()'); find(h.$('wholist'),'Bob').click(); await h.flush();
const last=h.calls.filter(c=>c.path==='/api/library').pop();
assert.equal(last.opts.headers['X-Viz-Profile'],'b0b');
""", who="main")


def test_adding_the_second_person_on_the_phone():
    page("""
await people([]); h.run('openSettings()'); await h.flush();
let [first,next]=inputs(); first.value='Ann'; next.value=' Bob ';
h.server.status=Object.assign({},S,{profiles:[ANN,BOB]});
find(h.$('people'),'Add').click(); await h.advance(50);
assert.deepEqual(h.sent('profile_add'),[{kind:'profile_add',name:'Bob',first:'Ann'}]);
assert.equal(h.store.get('vizwho'),'main'); assert.equal(h.shown('whobox'),false);    // that's who holds it
assert.equal(inputs().length,1);
""")


def test_renaming_and_removing_on_the_phone():
    page("""
await people([ANN,BOB]); h.run('openSettings()'); await h.flush();
find(h.$('people'),'Ann').click(); assert.equal(find(h.$('people'),'Remove'),undefined);   // the first one stays
find(h.$('people'),'Cancel').click(); find(h.$('people'),'Bob').click();
inputs()[0].value='Rob'; find(h.$('people'),'Save').click(); await h.advance(50);
assert.deepEqual(h.sent('profile_edit'),[{kind:'profile_edit',id:'b0b',name:'Rob',color:'#ff6b8b',no_takeover:false}]);
find(h.$('people'),'Bob').click(); find(h.$('people'),'Remove Bob').click();
assert.equal(h.sent('profile_remove').length,0);                       // asks first
assert.ok(h.$('people').textContent.includes("can't be undone"));
find(h.$('people'),'Keep').click(); find(h.$('people'),'Bob').click(); find(h.$('people'),'Remove Bob').click();
find(h.$('people'),'Remove').click(); await h.advance(50);
assert.deepEqual(h.sent('profile_remove'),[{kind:'profile_remove',id:'b0b'}]);
""", who="main")


# ── the desktop interface ──────────────────────────────────────────────────

class Backend(FakeBackend):
    who = None

    def picked(self):
        return self.who

    def pick(self, who):
        self.who = who

    def people(self, *people, who=""):
        self._set_status(dict(self.status, profiles=list(people), now=dict(self.status["now"], who=who)))


@pytest.fixture
def ui(tmp_path):
    QApplication.instance() or QApplication([])
    made = QmlInterface(Backend(), settings=QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
    warnings = []
    made.engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    root = made.load()
    settle(200)
    yield made, root
    root.close()
    made.deleteLater()
    settle()
    assert warnings == []


def test_rows_say_who_sits_here():
    assert rows({}, None) == rows({"profiles": []}, "main") == []
    ann, bob = rows({"profiles": [ANN, BOB]}, "b0b")
    assert (ann["initial"], ann["mine"], bob["initial"], bob["mine"]) == ("A", False, "B", True)
    assert rows({"profiles": [{"id": "x", "name": " "}, None, {"name": "no id"}]}, None)[0]["initial"] == "?"


def test_the_window_asks_who_once(ui):
    made, root = ui
    dialog, button = root.findChild(QObject, "whoDialog"), root.findChild(QObject, "whoButton")
    assert not dialog.property("visible") and not button.property("visible")
    made.backend.people(ANN, BOB)
    settle(50)
    assert dialog.property("visible") and not button.property("visible")
    loads = []
    made.library.reload = lambda: loads.append(1)
    made.people.pick("b0b")
    settle(400)
    assert made.backend.who == "b0b" and not dialog.property("visible") and button.property("visible")
    made.backend.people(ANN)
    settle(50)
    assert not dialog.property("visible") and not button.property("visible")


def test_an_older_server_has_no_people_section(ui):
    made, root = ui
    assert not made.people.supported and not root.findChild(QObject, "peopleList").property("visible")
    root.setProperty("page", "settings")
    made.backend.people()
    settle(50)
    assert made.people.supported and root.findChild(QObject, "peopleList").property("visible")


def test_adding_someone_picks_the_first_person_here(ui):
    made, root = ui
    made.backend.people()
    root.findChild(QObject, "personFirst").setProperty("text", "Ann")
    root.findChild(QObject, "personNew").setProperty("text", "Bob")
    settle(20)
    from PySide6.QtCore import QMetaObject
    QMetaObject.invokeMethod(root.findChild(QObject, "peopleList"), "addPerson")
    assert made.backend.sent[-1] == ("profile_add", {"name": "Bob", "first": "Ann"})
    assert made.backend.who == "main"


def test_whose_playback_it_is_when_its_someone_elses():
    backend = Backend()
    backend.who = "main"
    model = PeopleModel(backend)
    backend._set_status({"profiles": [ANN, BOB], "now": {"who": "b0b"}})
    assert model.watcher == "Bob" and model.current["name"] == "Ann"
    backend._set_status({"profiles": [ANN, BOB], "now": {"who": "main"}})
    assert model.watcher == ""
    backend._set_status({"profiles": [], "now": {"who": "main"}})
    assert model.watcher == "" and not model.asking
