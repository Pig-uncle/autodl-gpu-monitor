"""Standalone Windows console entry point for the bundled Google Colab CLI."""
import os
import sys


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def main(argv=None):
    _configure_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    os.environ.setdefault('PYTHONUTF8', '1')

    if os.environ.get('COLAB_CLI_NO_BROWSER') == '1':
        import webbrowser
        webbrowser.open = lambda *_a, **_kw: False

    if len(args) == 2 and args[0] == '--unassign':
        from colab_cli.common import state
        state.client.unassign(args[1])
        print(f'[colab] Unassigned {args[1]}')
        return 0

    from colab_cli.cli import app
    sys.argv = ['colab', *args]
    app()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
