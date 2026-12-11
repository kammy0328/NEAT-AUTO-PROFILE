from neatauto.resolve_api import ResolveLink


class Graph:
    def __init__(self, labels, can_set=True):
        self.labels = labels
        self.enabled = {i + 1: True for i in range(len(labels))}
        if not can_set:
            self.SetNodeEnabled = None

    def GetNumNodes(self):
        return len(self.labels)

    def GetNodeLabel(self, i):
        return self.labels[i - 1]

    def SetNodeEnabled(self, i, on):  # noqa: F811
        self.enabled[i] = on
        return True


class Item:
    def __init__(self, graph):
        self.g = graph

    def GetNodeGraph(self):
        return self.g


class Timeline:
    def __init__(self, tracks):
        self.tracks = tracks

    def GetTrackCount(self, kind):
        return len(self.tracks)

    def GetIsTrackEnabled(self, kind, t):
        return True

    def GetItemListInTrack(self, kind, t):
        return self.tracks[t - 1]


def _link(tl):
    link = ResolveLink()
    link.timeline = lambda: tl
    return link


def test_toggle_only_nr_nodes():
    a, b, c = Graph(["", "NR", "grade"]), Graph(["nr", "x", "NR"]), Graph(["grade"])
    link = _link(Timeline([[Item(a), Item(b)], [Item(c)]]))
    r = link.set_label_enabled("NR", False)
    assert r == {"changed": 2, "missing": 1, "failed": 0, "total": 3}
    assert a.enabled == {1: True, 2: False, 3: True}
    assert b.enabled == {1: False, 2: True, 3: False}
    r = link.set_label_enabled("nr", True)
    assert a.enabled[2] and b.enabled[1] and b.enabled[3]


def test_old_resolve_without_api_reports_failed():
    g = Graph(["NR"], can_set=False)
    r = _link(Timeline([[Item(g)]])).set_label_enabled("NR", False)
    assert r["failed"] == 1 and r["changed"] == 0
