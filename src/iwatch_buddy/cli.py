"""Click entry point for iwatch-buddy."""

from __future__ import annotations

import sys

import click
import httpx

from iwatch_buddy import __version__


@click.group(
    help="Mirror Claude Code PermissionRequest hooks to Apple Watch via ntfy.sh.",
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(__version__, prog_name="iwatch-buddy")
def main() -> None:
    pass


# ---- setup ---------------------------------------------------------------

@click.command("setup", help="Configure ntfy.sh topics. Sends a test notification to verify.")
@click.option("--prompt-topic", default=None,
              help="Topic your iPhone subscribes to (where prompts are pushed).")
@click.option("--response-topic", default=None,
              help="Topic the daemon subscribes to (where Watch button taps come back).")
@click.option("--server", default="https://ntfy.sh", show_default=True,
              help="ntfy server base URL.")
@click.option("--test/--no-test", default=True, show_default=True,
              help="POST a test notification to prompt_topic.")
def setup_cmd(
    prompt_topic: str | None,
    response_topic: str | None,
    server: str,
    test: bool,
) -> None:
    from iwatch_buddy import config as _config
    from iwatch_buddy.ntfy import topic_url

    cfg = _config.load()
    # Interactive prompts for any missing values.
    if not prompt_topic:
        default = cfg.ntfy.prompt_topic or ""
        prompt_topic = click.prompt(
            "Prompt topic (iPhone subscribes to this)",
            default=default, show_default=bool(default),
        )
    if not response_topic:
        default = cfg.ntfy.response_topic or (f"{prompt_topic}-response" if prompt_topic else "")
        response_topic = click.prompt(
            "Response topic (daemon subscribes to this)",
            default=default, show_default=bool(default),
        )

    prompt_topic = (prompt_topic or "").strip()
    response_topic = (response_topic or "").strip()
    if not prompt_topic or not response_topic:
        click.echo("Both topics are required.", err=True)
        sys.exit(2)
    if prompt_topic == response_topic:
        click.echo(
            "prompt-topic and response-topic must differ (otherwise the daemon "
            "would echo its own prompts back as responses).", err=True,
        )
        sys.exit(2)

    cfg.ntfy.server = server.rstrip("/")
    cfg.ntfy.prompt_topic = prompt_topic
    cfg.ntfy.response_topic = response_topic
    _config.save(cfg)

    click.echo(f"Saved config to {_config.paths.config_path()}")
    click.echo(f"  server:          {cfg.ntfy.server}")
    click.echo(f"  prompt_topic:    {cfg.ntfy.prompt_topic}")
    click.echo(f"  response_topic:  {cfg.ntfy.response_topic}")

    if test:
        url = topic_url(cfg.ntfy.server, cfg.ntfy.prompt_topic)
        click.echo(f"\nSending test notification to {url} ...")
        try:
            r = httpx.post(
                url,
                content=b"iwatch-buddy setup OK. Open ntfy on your iPhone to confirm.",
                headers={"Title": "iwatch-buddy test", "Priority": "default"},
                timeout=10.0,
            )
            r.raise_for_status()
            click.echo("OK. Check your iPhone / Apple Watch for the notification.")
        except Exception as e:  # noqa: BLE001
            click.echo(f"Test POST failed: {e}", err=True)
            sys.exit(2)

    click.echo("\nNext:")
    click.echo("  iwatch-buddy install-hook --tool claude --path ~/.claude/settings.json")
    click.echo("  iwatch-buddy serve")


main.add_command(setup_cmd)


# ---- install-hook / uninstall-hook --------------------------------------

@click.command("install-hook", help="Install the PermissionRequest hook into a settings.json.")
@click.option("--tool", required=True, help="Logical name (e.g. claude, claude-internal).")
@click.option("--path", "config_path", required=True, type=click.Path(dir_okay=False),
              help="Path to the CLI's settings.json.")
def install_hook_cmd(tool: str, config_path: str) -> None:
    from iwatch_buddy.install import install_hook as _install
    click.echo(_install(tool, config_path))


main.add_command(install_hook_cmd)


@click.command("uninstall-hook", help="Remove the iwatch-buddy hook from a previously-installed tool.")
@click.option("--tool", required=True)
@click.option("--path", "config_path", default=None, type=click.Path(dir_okay=False),
              help="Override path; default is whatever install-hook recorded.")
def uninstall_hook_cmd(tool: str, config_path: str | None) -> None:
    from iwatch_buddy.install import uninstall_hook as _uninstall
    click.echo(_uninstall(tool, config_path))


main.add_command(uninstall_hook_cmd)


# ---- hook (invoked by Claude Code; prints decision JSON) -----------------

@click.command("hook", help="Internal: called by Claude Code via the installed hook config.")
@click.option("--tool", required=False, default=None,
              help="Tool name passed through from settings.json.")
def hook_cmd(tool: str | None) -> None:  # noqa: ARG001 - tool arg is informational
    from iwatch_buddy.hook import run_hook
    sys.exit(run_hook())


main.add_command(hook_cmd)


# ---- serve (foreground daemon) ------------------------------------------

@click.command("serve", help="Run the iwatch-buddy daemon in the foreground. Ctrl-C to stop.")
def serve_cmd() -> None:
    from iwatch_buddy import config as _config
    from iwatch_buddy import daemon as _daemon

    cfg = _config.load()
    if not cfg.ntfy.prompt_topic or not cfg.ntfy.response_topic:
        click.echo(
            "ntfy topics not configured. Run `iwatch-buddy setup` first.", err=True,
        )
        sys.exit(2)

    _daemon.configure_logging()
    rc = _daemon.run_daemon(cfg.ntfy)
    sys.exit(rc)


main.add_command(serve_cmd)


if __name__ == "__main__":
    main()
