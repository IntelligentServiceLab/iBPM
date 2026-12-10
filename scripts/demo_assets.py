"""Create or verify separate, relocatable base/adapter/tokenizer file manifests."""
import argparse
import hashlib
import json
from pathlib import Path


def inventory(base, adapter):
    result = {}
    for label, root in [('base', Path(base)), ('adapter', Path(adapter))]:
        if not root.is_dir():
            raise ValueError('Asset directory missing')
        for f in sorted(root.rglob('*')):
            if f.is_symlink():
                raise ValueError('Materialize asset symlinks before inventory')
            if f.is_file():
                digest = hashlib.sha256()
                with f.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
                result[label + '/' + f.relative_to(root).as_posix()] = {'bytes': f.stat().st_size, 'sha256': digest.hexdigest()}
    for required in ['base/config.json', 'base/tokenizer_config.json', 'adapter/adapter_config.json']:
        if required not in result:
            raise ValueError('Required model configuration missing')
    for label in ('base', 'adapter'):
        if not any(k.startswith(label + '/') and k.endswith(('.safetensors', '.bin')) for k in result):
            raise ValueError('Model weights missing')
    if not any(k in result for k in ('base/tokenizer.json', 'base/tokenizer.model')):
        raise ValueError('Tokenizer missing')
    for index in Path(base).glob('*.index.json'):
        for name in set(json.loads(index.read_text())['weight_map'].values()):
            if 'base/' + name not in result:
                raise ValueError('Weight shard missing')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', required=True)
    p.add_argument('--adapter', required=True)
    p.add_argument('--manifest', required=True)
    p.add_argument('--create', action='store_true')
    p.add_argument('--identity', help='Human source/revision/checkpoint description; mandatory for create')
    a = p.parse_args()
    files = inventory(a.base, a.adapter)
    if a.create:
        if not a.identity:
            p.error('--identity required')
        with Path(a.manifest).open('x', encoding='utf-8') as stream:
            json.dump({'identity': a.identity, 'files': files}, stream, indent=2)
    elif files != json.loads(Path(a.manifest).read_text(encoding='utf-8'))['files']:
        raise ValueError('Asset manifest mismatch')
    print(json.dumps({'status': 'inventoried' if a.create else 'verified', 'files': len(files),
                      'bytes': sum(f['bytes'] for f in files.values()), 'inference': 'not_checked'}))


if __name__ == '__main__':
    main()
