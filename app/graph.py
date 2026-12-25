"""A tiny state-graph runner with the same shape as LangGraph (add_node / add_edge / add_conditional_edges /
compile / invoke). LangGraph itself depends on compiled packages that locked-down laptops often block, so this
pure-Python version keeps the same design. On an unrestricted machine you can swap it for LangGraph by changing
the import in orchestrator.py."""
END = "__end__"


class StateGraph:
    def __init__(self):
        self._nodes, self._edges, self._cond, self._entry = {}, {}, {}, None

    def add_node(self, name, fn):
        self._nodes[name] = fn

    def set_entry_point(self, name):
        self._entry = name

    def add_edge(self, a, b):
        self._edges[a] = b

    def add_conditional_edges(self, a, router, mapping):
        self._cond[a] = (router, mapping)

    def compile(self):
        if self._entry is None:
            raise ValueError("entry point not set")
        return self

    def invoke(self, state: dict) -> dict:
        state, cur = dict(state), self._entry
        for _ in range(100):          # guard against accidental loops
            if cur == END:
                return state
            state.update(self._nodes[cur](state) or {})
            if cur in self._cond:
                router, mapping = self._cond[cur]
                cur = mapping[router(state)]
            else:
                cur = self._edges.get(cur, END)
        raise RuntimeError("graph did not finish within 100 steps")
