"""One explicit bounded QMT core read; default mode never connects.

Examples (preparation only without --live):
  python scripts/qmt_core_readonly.py --upstream-src data/demo_pipe_20261014/upstream/src \
    --account-id 12345678 --pipe-name qmt_core --method get_ticks \
    --params-file data/read-params.json --output data/read-result.json

Only query/subscription reads and the nonfinancial signed control_probe are
allowed. This is not an order sender; all financial actions remain with the
central coordinator. Date/count limits are enforced by the stable core.
"""
import argparse
import importlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from qmt_bridge.pipe_auth import AUTH_PARAM
from qmt_bridge.pipe_control import PipeControl, READ_METHODS, single_call_sender

ALLOWED_METHODS = READ_METHODS | frozenset(('control_probe',))


def _load_transport(source, account_id, pipe_name):
    """Lazy dependency import; this function is unreachable in dry-run mode."""
    source = Path(source).resolve()
    if not source.is_dir():
        raise ValueError('explicit upstream source directory required')
    sys.path.insert(0, str(source))
    module = importlib.import_module('bigqmt_signal_trader.transports.pipe_transport')
    try:
        Path(module.__file__).resolve().relative_to(source)
    except ValueError:
        raise ValueError('transport imported from a different source tree') from None
    version = importlib.import_module('bigqmt_signal_trader.version')
    if version.__version__ != '0.3.71':
        raise ValueError('reviewed upstream0.3.71 source required')
    return module.NamedPipeTransport(account_id=account_id, pipe_name=pipe_name,
                                     connect_timeout_seconds=2)


def _sanitize(value):
    """Persist result data only, excluding credentials/auth envelopes."""
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()
                if key != AUTH_PARAM and 'accountkey' not in str(key).lower().replace('_', '')
                and str(key).lower() not in (
                    'secret', 'password', 'token', 'mac', 'controller_key',
                    '_qmt_core_key', 'key', 'authorization')}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


def run(args, transport_factory=None):
    """Validate first, explicitly connect once only with --live, always close."""
    if args.method not in ALLOWED_METHODS:
        raise ValueError('financial and arbitrary methods are forbidden in readonly CLI')
    if (not args.account_id.isascii() or not args.account_id.isdigit()
            or not 4 <= len(args.account_id) <= 24):
        raise ValueError('explicit numeric account required')
    if (not args.pipe_name or len(args.pipe_name) > 128
            or any(not (c.isascii() and (c.isalnum() or c == '_')) for c in args.pipe_name)):
        raise ValueError('invalid local pipe prefix')
    output = Path(args.output).resolve()
    try:
        output.relative_to((ROOT/'data').resolve())
    except ValueError:
        raise ValueError('private query results must stay inside ignored project data') from None
    if output.exists():
        raise FileExistsError('query result exists; do not overwrite evidence')
    params = {} if args.params_file is None else json.loads(Path(args.params_file).read_text(encoding='utf-8'))
    if type(params) is not dict or AUTH_PARAM in params:
        raise ValueError('plain JSON parameters required')
    if args.method == 'control_probe' and args.key_file is None:
        raise ValueError('nonfinancial control_probe requires explicit controller key file')
    if not args.live:
        return dict(live=False, connected=False, method=args.method, output=str(output))
    secret = None
    if args.key_file is not None:
        secret = Path(args.key_file).read_text(encoding='ascii').strip()
    factory = transport_factory or _load_transport
    transport = factory(args.upstream_src, args.account_id, args.pipe_name)
    try:
        control = PipeControl(single_call_sender(transport), secret, args.account_id)
        info = control.fetch_deployment()  # strict family/native/business/session checks
        result = control.call(args.method, params)  # one requested call, no automatic retry
        saved = dict(live=True, method=args.method, bridge_family=info['bridge_family'],
                     account_id=args.account_id, data=_sanitize(result))
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x', encoding='utf-8') as f:
            json.dump(saved, f, ensure_ascii=False, indent=2, allow_nan=False)
        return dict(live=True, connected=True, method=args.method, output=str(output))
    finally:
        transport.stop()  # only this CLI's owned transport, never QMT/server/push


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream-src', required=True, type=Path)
    parser.add_argument('--account-id', required=True)
    parser.add_argument('--pipe-name', required=True)
    parser.add_argument('--method', required=True)
    parser.add_argument('--params-file', type=Path)
    parser.add_argument('--key-file', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--live', action='store_true')
    print(json.dumps(run(parser.parse_args(argv)), ensure_ascii=False))


if __name__ == '__main__':
    main()
