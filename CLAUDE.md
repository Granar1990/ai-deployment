# Working on the mesh through Remote Desktop Commander

Cloud sessions reach the owner's machines through the `Remote_Desktop_Commander` MCP tools. This file holds the rules that keep those calls from failing. It deliberately contains no addresses, usernames or paths: this repository is public. Look such details up on the machine itself, as described below.

## Pick the device explicitly

- Several devices are online at once, so pass `deviceId` on every call. Get the IDs from `list_devices`.
- There are four Linux nodes (`alto-halo395`, `alto-halo495`, `alto-5820`, `alto-5810`) and one Windows node (`Alto-1`).
- Ignore offline duplicate entries in `list_devices`.

## Things that are always refused

- `sudo`, `su`, `dd`, `mount`, `shutdown`, `reboot`, `iptables`, `passwd` and `useradd` are on Desktop Commander's blocked list on every node. On Windows, `reg`, `net`, `sc`, `netsh`, `runas` and `takeown` are blocked too. Do not retry them or look for a way around the block.
- Use `systemctl --user` and `journalctl --user` instead. Hand anything that needs root to the owner as a written step.
- The blocked-command parser also rejects inline loops such as `for x in ...; do ...; done`. Put the loop in a script file, or pipe it through `bash -s <<'EOF' ... EOF`.

## Linux shells: where PATH and environment come from

- `start_process` runs bash as a **non-interactive login shell**.
  - `/etc/profile` resets PATH, then `~/.profile` runs. The `Environment=` lines in the Desktop Commander systemd unit do **not** reach your commands.
  - `~/.bashrc` returns early for non-interactive shells, so exports placed in it have no effect on remote commands.
- To change PATH or set a variable for remote commands, edit `~/.profile`. Tools placed in `~/.local/bin` are picked up once that directory exists.
- Do not repoint `~/.local/bin/node` on alto-5820. It belongs to another agent (Hermes).

## Commands that finish cleanly

- `start_process` waits at most about 3 seconds before it returns.
  - Give one-shot commands `timeout N` and `</dev/null`. Desktop Commander keeps stdin open, so a command that reads stdin will hang for days.
  - Read the initial output first. Call `read_process_output` only for a PID that is still running.
  - `force_terminate` the sessions you start and do not need.
- Run anything long through `systemd-run --user --unit=<name> --collect <cmd>`. A plain background job lives inside the Desktop Commander service and dies when that service restarts or is upgraded.
- Call `create_directory` before writing into a path that may not exist.
- `fileWriteLineLimit` is 50 on every node unless the owner changes it. For longer files, write in chunks (`rewrite`, then `append`) and re-read the result.

## Model servers

- Ollama listens on a LAN address on some nodes, not on localhost, so `ollama` with no `OLLAMA_HOST` reports that the server is down when it is not.
  - Find the real address with `ss -tlnp | grep 11434` (Linux) or `Get-NetTCPConnection -State Listen -LocalPort 11434` (Windows).
  - On alto-5820, `~/.profile` already exports the right `OLLAMA_HOST`.
  - On Alto-1, prefix commands with `$env:OLLAMA_HOST='<address>:11434';`.
  - On alto-5810, Ollama runs in a container. Use `docker exec ollama ollama ...`.
- On alto-halo395, `docker` is a podman shim and prints a warning on every call. The warning is harmless.
- Do not change model server binds, GPU placement or model loads. They are owner decisions.

## Alto-1 (Windows)

- The default shell is Windows PowerShell 5.1. Write PowerShell, not bash. Use `python`, because `python3` resolves to the Microsoft Store stub.
- Linux work runs in WSL. Write the Linux side to a script file and run that file, rather than quoting bash through PowerShell.
- Any read of an sshfs mount inside WSL can hang. Wrap it in `timeout`.

## Records and approvals

- Gate House is a private Google Drive folder. Findings, gaps and requests for a recommendation go there as dated `.txt` or `.md` files.
- Gate House answers are advisory. They are not approval. Only the owner approves a change to a node.
- Before changing a file on a node, back it up next to the original as `<file>.bak-<YYYYMMDD>-<reason>`, and say how to undo the change.
