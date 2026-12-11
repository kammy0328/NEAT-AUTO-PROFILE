from neatauto.resolve_api import ResolveLink, frames_to_tc


def test_frames_to_tc():
    assert frames_to_tc(86400 * 24, 24) == "24:00:00:00"
    assert frames_to_tc(90000 + 12, 25) == "01:00:00:12"


class TL:
    def __init__(self, name):
        self.name = name

    def GetName(self):
        return self.name


class Project:
    def __init__(self, name, tls):
        self.name, self.tls, self.cur = name, tls, tls[0]

    def GetName(self):
        return self.name

    def GetCurrentTimeline(self):
        return self.cur

    def GetTimelineCount(self):
        return len(self.tls)

    def GetTimelineByIndex(self, i):
        return self.tls[i - 1]

    def SetCurrentTimeline(self, tl):
        self.cur = tl
        return True


class PM:
    """폴더 트리: root > 2612 > KJW 안에 프로젝트."""
    def __init__(self, project):
        self.path, self.project, self.loaded = [], project, None

    def GetCurrentFolder(self):
        return self.path[-1] if self.path else ""

    def GotoParentFolder(self):
        if not self.path:
            return False
        self.path.pop()
        return True

    def GotoRootFolder(self):
        self.path = []
        return True

    def OpenFolder(self, n):
        self.path.append(n)
        return True

    def GetCurrentProject(self):
        return self.loaded

    def LoadProject(self, name):
        if self.path == ["2612", "KJW"] and name == self.project.GetName():
            self.loaded = self.project
            return self.project
        return None


class Resolve:
    def __init__(self, pm):
        self.pm, self.page = pm, "edit"

    def GetProjectManager(self):
        return self.pm

    def OpenPage(self, p):
        self.page = p
        return True


def test_context_and_reopen():
    proj = Project("New Project 3", [TL("A"), TL("MV_cut")])
    proj.cur = proj.tls[1]
    pm = PM(proj)
    pm.path = ["2612", "KJW"]
    pm.loaded = proj
    link = ResolveLink()
    link.resolve = Resolve(pm)
    ctx = link.context()
    assert ctx == {"project": "New Project 3", "folders": ["2612", "KJW"], "timeline": "MV_cut"}
    assert pm.path == ["2612", "KJW"]                      # 폴더 위치는 원래대로

    # 재시작 뒤: 프로젝트 매니저 루트, 프로젝트 안 열림, 타임라인은 첫 번째
    proj2 = Project("New Project 3", [TL("A"), TL("MV_cut")])
    pm2 = PM(proj2)
    r2 = Resolve(pm2)
    link2 = ResolveLink()
    link2.resolve = r2
    link2.reopen(ctx)
    assert pm2.loaded is proj2 and proj2.cur.GetName() == "MV_cut" and r2.page == "color"


def test_resume_file_roundtrip(tmp_path, monkeypatch):
    from neatauto import runner
    monkeypatch.setattr(runner, "app_dir", lambda: str(tmp_path))
    runner.write_resume({"ctx": {"project": "p"}, "start": 10, "iid": "x", "restarts": 1, "time": __import__("time").time()})
    r = runner.read_resume()
    assert r["start"] == 10 and r["restarts"] == 1
    runner.clear_resume()
    assert runner.read_resume() is None
