"""Exact, source-selected release scopes; directory contents never select a scope."""
import json
from pathlib import Path

ALL_TARGETS = ('windows-x86_64', 'macos-arm64', 'linux-x86_64')
LEGACY = 'legacy-all'
WINDOWS_212 = 'windows-v212'


class PolicyError(ValueError):
    pass


def targets(policy):
    if policy == LEGACY:
        return ALL_TARGETS
    if policy == WINDOWS_212:
        return ('windows-x86_64',)
    raise PolicyError('Unknown installer release policy')


def source_policy(root, preview=False):
    path = Path(root).parent / 'profiles/installer-release.json'
    policy = LEGACY
    if path.is_symlink():
        raise PolicyError('Installer release policy must be an ordinary source file')
    if path.exists():
        if not path.is_file() or path.stat().st_size > 4096:
            raise PolicyError('Installer release policy is missing or oversized')
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError) as exc:
            raise PolicyError('Invalid installer release policy') from exc
        if (not isinstance(record, dict) or set(record) != {'schema_version', 'policy'}
                or type(record['schema_version']) is not int or record['schema_version'] != 1):
            raise PolicyError('Invalid installer release policy fields')
        policy = record['policy']
        targets(policy)
    return LEGACY if preview else policy


def manifest_policy(record):
    """Old schema1 means the complete legacy set; schema2 names a known exact scope."""
    if not isinstance(record, dict) or type(record.get('schema_version')) is not int:
        raise PolicyError('Invalid release platform policy manifest')
    if record['schema_version'] == 1:
        if 'platform_policy' in record or 'targets' in record:
            raise PolicyError('Legacy manifests cannot override their platform policy')
        return LEGACY
    if (record['schema_version'] != 2 or record.get('kind') != 'release'
            or record.get('platform_policy') != WINDOWS_212
            or record.get('targets') != list(targets(WINDOWS_212))):
        raise PolicyError('Invalid explicit release platform policy')
    return WINDOWS_212


def retail_target(policy, host, preview=False):
    if host not in targets(policy):
        raise PolicyError('Host is outside this source release policy')
    if preview:
        return None
    return 'retail-v2.12' if policy == WINDOWS_212 else 'retail-v1.0'
