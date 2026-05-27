from typing import Callable, Dict, Any

class WorkflowGraph:
    def __init__(self):
        self.nodes = {}
        self.edges = {}
        self.start_node = None

    def add_node(self, name: str, func: Callable):
        self.nodes[name] = func
        
    def set_entry_point(self, name: str):
        self.start_node = name
        
    def add_edge(self, from_node: str, to_node: str):
        self.edges[from_node] = to_node
        
    def add_conditional_edges(self, source: str, condition: Callable, mapping: Dict[str, str]):
        self.edges[source] = {"condition": condition, "mapping": mapping}

    def run(self, state: Dict[str, Any]) -> Dict[str, Any]:
        curr_node = self.start_node
        while curr_node and curr_node != "END":
            func = self.nodes[curr_node]
            state = func(state)
            
            # Find next node
            edge = self.edges.get(curr_node)
            if edge is None:
                break
                
            if isinstance(edge, dict):
                # Conditional
                next_key = edge["condition"](state)
                curr_node = edge["mapping"].get(next_key, "END")
            else:
                curr_node = edge
                
        return state
