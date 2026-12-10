"""Lossless object-member collection before strict GenerationPlan decoding."""
import json
import re


class DuplicateJSONKeyError(ValueError):
    """A JSON object contains an ambiguous repeated member."""

    code = 'duplicate_json_key'

    def __init__(self, path):
        self.path = path
        super().__init__(f'Duplicate JSON key at {path}')


class _ObjectPairs(list):
    pass


def parse_plan_json(raw):
    """Reject duplicates at every depth before constructing any dictionaries."""
    tree = json.loads(raw, object_pairs_hook=_ObjectPairs)

    def decode(value, path):
        if isinstance(value, _ObjectPairs):
            seen = set()
            for key, _ in value:
                child = path + ('.' + key if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key)
                                else '[' + json.dumps(key, ensure_ascii=True) + ']')
                if key in seen:
                    raise DuplicateJSONKeyError(child)
                seen.add(key)
            return {key: decode(item, path + ('.' + key if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key)
                        else '[' + json.dumps(key, ensure_ascii=True) + ']')) for key, item in value}
        if isinstance(value, list):
            return [decode(item, f'{path}[{index}]') for index, item in enumerate(value)]
        return value

    return decode(tree, '$')
