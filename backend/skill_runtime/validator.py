import yaml


class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent) or self.peek_event().anchor:
            raise ValueError("YAML references disabled")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(mapping) != len(node.value):
            raise ValueError("duplicate key")
        return mapping


def header(front):
    try:
        return yaml.load(front, Loader=StrictLoader)
    except (yaml.YAMLError, RecursionError, TypeError) as exc:
        raise ValueError("invalid header") from exc
