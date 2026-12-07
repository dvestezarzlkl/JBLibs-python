import logging
from dataclasses import dataclass
import fnmatch
import os
import pwd
import re
import shlex
import subprocess
import tempfile
from typing import Tuple

log = logging.getLogger("sshd")

"""Modul pro správu SSHD konfigurace pro SFTP uživatele.
Obsahuje funkce pro vytváření, mazání a úpravu SSHD konfiguračních souborů
pro jednotlivé SFTP uživatele, stejně jako pro správu jejich jail adresářů a SSH klíčů.

- možnost testOnly pro ensureJail - pouze otestuje existenci jail adresáře bez vytváření
- podpora odinstalace SSH klíče z authorized_keys souboru uživatele
"""

from ...JBLibs import helper as jhlp
from shutil import which
from ..systemdService import c_service

SSHD_CONFIG = "/etc/ssh/sshd_config"
SSHD_DIR = "/etc/ssh/sshd_config.d"
_BACKEND_DROPIN = "dropin"
_BACKEND_MAIN = "main"
_SAFE_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")

TPL = """# Auto-generated SFTP jail config for user: {user}

Match User {user}
    ChrootDirectory {jail}
    ForceCommand internal-sftp
    PasswordAuthentication no
    AuthorizedKeysFile {authKey}
    X11Forwarding no
    AllowTcpForwarding no
    PermitTunnel no
"""


@dataclass(frozen=True)
class _FileSnapshot:
    path: str
    existed: bool
    content: bytes
    mode: int | None


def _safe_user(user: str) -> bool:
    return isinstance(user, str) and bool(_SAFE_USER_RE.fullmatch(user))


def _dropin_path(user: str) -> str:
    return os.path.realpath(os.path.join(SSHD_DIR, f"sftp-{user}.conf"))


def _main_path() -> str:
    return os.path.realpath(SSHD_CONFIG)


def _managed_markers(user: str) -> tuple[str, str]:
    return (
        f"# BEGIN SysApps SFTP user: {user}",
        f"# END SysApps SFTP user: {user}",
    )


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def _snapshot(path: str) -> _FileSnapshot:
    path = os.path.realpath(path)
    if not os.path.exists(path):
        return _FileSnapshot(path, False, b"", None)
    if not os.path.isfile(path):
        raise RuntimeError(f"Managed SSHD path is not a regular file: {path}")
    stat = os.stat(path)
    with open(path, "rb") as handle:
        content = handle.read()
    return _FileSnapshot(path, True, content, stat.st_mode & 0o777)


def _write_atomic(path: str, content: str | bytes, *, create_parent: bool = False) -> None:
    path = os.path.realpath(path)
    parent = os.path.dirname(path)
    if create_parent:
        os.makedirs(parent, mode=0o755, exist_ok=True)
    elif not os.path.isdir(parent):
        raise RuntimeError(f"Parent directory does not exist: {parent}")

    data = content.encode("utf-8") if isinstance(content, str) else content
    mode = os.stat(path).st_mode & 0o777 if os.path.isfile(path) else 0o644
    fd, staged = tempfile.mkstemp(prefix=".jb-sftp-sshd-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staged, mode)
        os.replace(staged, path)
        staged = ""
    finally:
        if staged and os.path.exists(staged):
            os.unlink(staged)


def _restore(snapshot: _FileSnapshot) -> None:
    if snapshot.existed:
        _write_atomic(snapshot.path, snapshot.content)
        if snapshot.mode is not None:
            os.chmod(snapshot.path, snapshot.mode)
    elif os.path.exists(snapshot.path):
        os.unlink(snapshot.path)


def _remove_managed_main_block(content: str, user: str) -> str:
    begin, end = _managed_markers(user)
    lines = content.splitlines(keepends=True)
    starts = [idx for idx, line in enumerate(lines) if line.strip() == begin]
    ends = [idx for idx, line in enumerate(lines) if line.strip() == end]
    if not starts and not ends:
        return content
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise RuntimeError(f"Malformed SysApps SFTP block for user {user}.")
    del lines[starts[0]:ends[0] + 1]
    return "".join(lines)


def _render_managed_main(content: str, user: str, sftp_config: str) -> str:
    content = _remove_managed_main_block(content, user)
    begin, end = _managed_markers(user)
    if content and not content.endswith("\n"):
        content += "\n"
    if content and not content.endswith("\n\n"):
        content += "\n"
    return content + begin + "\n" + sftp_config.rstrip() + "\n" + end + "\n"


def _global_include_patterns(config_path: str) -> tuple[str, ...]:
    patterns: list[str] = []
    for line_no, raw in enumerate(_read_text(config_path).splitlines(), start=1):
        try:
            fields = shlex.split(raw, comments=True, posix=True)
        except ValueError as exc:
            raise RuntimeError(
                f"Cannot parse sshd_config line {line_no}: {exc}"
            ) from exc
        if not fields:
            continue
        directive = fields[0].lower()
        if directive == "match":
            break
        if directive == "include":
            patterns.extend(fields[1:])
    return tuple(patterns)


def _include_matches_dropin(pattern: str, config_path: str) -> bool:
    if not os.path.isabs(pattern):
        pattern = os.path.join(os.path.dirname(config_path), pattern)
    pattern_parts = os.path.normpath(pattern).split(os.sep)
    probe_parts = os.path.normpath(
        os.path.join(SSHD_DIR, "sysapps-sftp-probe.conf")
    ).split(os.sep)
    if len(pattern_parts) != len(probe_parts):
        return False
    return all(
        fnmatch.fnmatchcase(value, expected)
        for value, expected in zip(probe_parts, pattern_parts)
    )


def detect_sshd_config_backend() -> str | None:
    """Select the SFTP SSHD backend from the live validated configuration.

    Drop-ins are used only when the global sshd_config actually includes the
    managed drop-in directory. Directory existence alone is never evidence.
    """
    main_path = _main_path()
    if not os.path.isfile(main_path):
        log.error(f" < Main sshd config does not exist: {main_path}")
        return None
    if not validate_sshd_config():
        log.error(" < Current sshd configuration is invalid; refusing SFTP mutation.")
        return None
    try:
        patterns = _global_include_patterns(main_path)
    except (OSError, UnicodeError, RuntimeError) as exc:
        log.error(f" < Cannot inspect sshd Include capability: {exc}")
        return None
    if any(_include_matches_dropin(pattern, main_path) for pattern in patterns):
        return _BACKEND_DROPIN
    return _BACKEND_MAIN


def _effective_sshd_values(user: str) -> dict[str, str] | None:
    sshd_bin = which("sshd")
    if sshd_bin is None and os.path.isfile("/usr/sbin/sshd"):
        sshd_bin = "/usr/sbin/sshd"
    if sshd_bin is None:
        log.error(" < Cannot inspect effective sshd config: sshd binary was not found.")
        return None
    try:
        proc = subprocess.run(
            [
                sshd_bin,
                "-T",
                "-C",
                f"user={user},host=localhost,addr=127.0.0.1",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        log.error(f" < Failed to inspect effective sshd config: {exc}")
        return None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        log.error(f" < Effective sshd config probe failed: {detail}")
        return None
    values: dict[str, str] = {}
    for raw in proc.stdout.splitlines():
        key, sep, value = raw.partition(" ")
        if sep:
            values[key.strip().lower()] = value.strip()
    return values


def validate_sftp_effective(user: str, jail: str, auth_key: str) -> bool:
    values = _effective_sshd_values(user)
    if values is None:
        return False
    expected = {
        "forcecommand": "internal-sftp",
        "chrootdirectory": jail,
        "passwordauthentication": "no",
        "x11forwarding": "no",
        "allowtcpforwarding": "no",
        "permittunnel": "no",
    }
    for key, wanted in expected.items():
        actual = values.get(key, "")
        if actual != wanted:
            log.error(
                f" < Effective sshd mismatch for {user}: "
                f"{key}={actual!r}, expected {wanted!r}."
            )
            return False
    auth_files = values.get("authorizedkeysfile", "").split()
    if auth_key not in auth_files:
        log.error(
            f" < Effective sshd mismatch for {user}: "
            f"AuthorizedKeysFile={values.get('authorizedkeysfile', '')!r}, "
            f"expected {auth_key!r}."
        )
        return False
    return True

def ensureSSHDir(user:str, create:bool=True)->str|None:
    """Zajistí, že uživatel má ve svém domovském adresáři vytvořený adresář .ssh.
    Returns:
        str: cesta k adresáři .ssh   
        None: pokud uživatel neexistuje        
    """    
    log.info(f"Ensuring .ssh directory exists for user {user}")
    home=jhlp.getUserHome(user)
    if home is None:
        log.error(f" < Cannot determine home directory for user {user}.")
        return None
                
    ssh_dir = os.path.join(home, ".ssh")
    if not os.path.exists(ssh_dir) and not create:
        log.error(f" < .ssh directory does not exist for user {user} and create is False.")
        return None
    
    if os.path.isdir(ssh_dir):
        log.info(f" < .ssh directory already exists for user {user} at {ssh_dir}.")
        return ssh_dir
    elif os.path.exists(ssh_dir) and not os.path.isdir(ssh_dir):
        log.error(f" < .ssh path exists but is not a directory for user {user} at {ssh_dir}.")
        return None
    
    try:
        if not os.path.exists(ssh_dir):
            os.makedirs(ssh_dir, exist_ok=True)
    except Exception as e:
        log.error(f" < Failed to create .ssh directory for user {user}: {e}")
        log.exception(e)
        return
    try:
        pw = pwd.getpwnam(user)
        os.chown(ssh_dir, pw.pw_uid, pw.pw_gid)
        os.chmod(ssh_dir, 0o700)
        log.info(f" < Successfully ensured .ssh directory for user {user} at {ssh_dir}.")
        return ssh_dir
    except Exception as e:
        log.error(f" < User {user} does not exist. Cannot set ownership for .ssh directory.")
        log.exception(e)
        return None

def __write_sshd_config(user, jail)-> str|None:
    """Create/update one SysApps-managed SFTP Match block transactionally."""
    log.info(f"Writing sshd config for user {user} with jail {jail}")
    if not _safe_user(user):
        log.error(f" < Unsafe SFTP username for sshd config: {user!r}")
        return None
    if not jhlp.userExists(user):
        log.error(f" < User {user} does not exist. Cannot write sshd config.")
        return None

    ssh_dir = ensureSSHDir(user, create=True)
    if ssh_dir is None:
        log.error(f" < Failed to ensure .ssh directory for user {user}.")
        return None
    auth_key = os.path.join(ssh_dir, "authorized_keys")
    content = TPL.format(user=user, jail=jail, authKey=auth_key)

    backend = detect_sshd_config_backend()
    if backend is None:
        return None

    main_path = _main_path()
    dropin_path = _dropin_path(user)
    try:
        main_snapshot = _snapshot(main_path)
        dropin_snapshot = _snapshot(dropin_path)
    except Exception as exc:
        log.error(f" < Failed to snapshot SSHD config before SFTP change: {exc}")
        return None

    try:
        if backend == _BACKEND_DROPIN:
            log.info(f" - Using active sshd Include drop-in backend for {user}.")
            main_content = _read_text(main_path)
            cleaned = _remove_managed_main_block(main_content, user)
            if cleaned != main_content:
                _write_atomic(main_path, cleaned)
            _write_atomic(dropin_path, content, create_parent=True)
            managed_path = dropin_path
        elif backend == _BACKEND_MAIN:
            log.info(
                f" - sshd_config.d is not actively included; "
                f"using managed block in {main_path} for {user}."
            )
            main_content = _read_text(main_path)
            rendered = _render_managed_main(main_content, user, content)
            _write_atomic(main_path, rendered)
            if os.path.exists(dropin_path):
                os.unlink(dropin_path)
            managed_path = main_path
        else:
            raise RuntimeError(f"Unknown SSHD backend: {backend}")

        if not validate_sshd_config():
            raise RuntimeError("sshd -t rejected the candidate SFTP configuration.")
        if not validate_sftp_effective(user, jail, auth_key):
            raise RuntimeError(
                "sshd -T -C did not expose the expected SFTP jail configuration."
            )
        log.info(
            f" < Effective SFTP sshd configuration for {user} verified "
            f"through {backend} backend."
        )
        return managed_path
    except Exception as exc:
        log.error(f" < SFTP sshd update failed for {user}; rolling back: {exc}")
        try:
            _restore(main_snapshot)
            _restore(dropin_snapshot)
            if not validate_sshd_config():
                log.critical(
                    " < SSHD configuration is invalid even after SFTP rollback."
                )
        except Exception as restore_exc:
            log.critical(
                f" < Failed to restore SSHD configuration after SFTP error: "
                f"{restore_exc}"
            )
        return None


def remove_sshd_config(user:str)-> bool:
    """Remove only SysApps-managed SFTP SSHD state from both supported backends."""
    log.info(f"Removing sshd config for user {user}")
    if not _safe_user(user):
        log.error(f" < Unsafe SFTP username for sshd config removal: {user!r}")
        return False

    main_path = _main_path()
    dropin_path = _dropin_path(user)
    try:
        main_snapshot = _snapshot(main_path)
        dropin_snapshot = _snapshot(dropin_path)
    except Exception as exc:
        log.error(f" < Failed to snapshot SSHD config before removal: {exc}")
        return False

    try:
        main_content = _read_text(main_path)
        cleaned = _remove_managed_main_block(main_content, user)
        if cleaned != main_content:
            _write_atomic(main_path, cleaned)
        if os.path.exists(dropin_path):
            os.unlink(dropin_path)

        if not validate_sshd_config():
            raise RuntimeError("sshd -t rejected configuration after SFTP removal.")
        if jhlp.userExists(user) and _effective_sshd_values(user) is None:
            raise RuntimeError(
                "sshd -T -C could not validate the effective configuration after removal."
            )
        log.info(f" < Successfully removed SysApps-managed SFTP sshd config for {user}.")
        return True
    except Exception as exc:
        log.error(f" < Failed to remove SFTP sshd config for {user}; rolling back: {exc}")
        try:
            _restore(main_snapshot)
            _restore(dropin_snapshot)
            if not validate_sshd_config():
                log.critical(
                    " < SSHD configuration is invalid even after SFTP rollback."
                )
        except Exception as restore_exc:
            log.critical(
                f" < Failed to restore SSHD configuration after removal error: "
                f"{restore_exc}"
            )
        return False

def deleteSSHKey(user:str,public_key:str|list[str])->bool:
    """Odstraní zadaný veřejný SSH klíč ze souboru authorized_keys uživatele.
    Args:
        public_key (str): veřejný SSH klíč
    Returns:
        None|str: None pokud vše ok, jinak seznam chyba - nekritická
    Raises:
        RuntimeError: pokud uživatel není správně inicializován nebo dojde k chybě při mazání klíče
    """
    log.info(f"Deleting SSH key for user {user}")
    sshDir=ensureSSHDir(user,create=False)
    if sshDir is None:
        # vpodstatě není chyna pokud uživatel nemá .ssh adresář
        log.warning(f" < Cannot ensure .ssh directory for user {user}.")
        return True
    ak_file = os.path.join( sshDir, "authorized_keys")
    if not os.path.exists(ak_file):
        # vpodstatě není chyna pokud uživatel nemá authorized_keys soubor
        log.warning(f" < authorized_keys file does not exist for user {user}.")
        return True

    try:
        # načteme existující klíče
        existing_keys = set()
        with open(ak_file, "r") as f:
            for line in f:
                existing_keys.add(line.strip())
        
        if public_key.strip() in existing_keys:
            existing_keys.remove(public_key.strip())
            with open(ak_file, "w") as f:
                for key in existing_keys:
                    f.write(key + "\n")
                    
        log.info(f" < Successfully removed SSH key for user {user}.") 
    except Exception as e:
        log.error(f" < Failed to delete SSH key for user {user}: {e}")
        log.exception(e)
        return False
    return True

def ensure_ssh_key(username:str,public_key:str)->str|None:
    """Zajistí, že uživatel má ve svém domovském adresáři nainstalovaný zadaný veřejný SSH klíč.
    Args:
        public_key (str): veřejný SSH klíč
    Returns:
        str: cesta k souboru s autorizovanými klíči
        None: pokud při chybě
    """
    log.info(f"Ensuring SSH key for user {username}")
    sshDir=ensureSSHDir(username,create=True)
    if sshDir is None:
        log.error(f" < Failed to ensure .ssh directory for user {username}.")
        return None
    
    ak_file = os.path.join( sshDir, "authorized_keys")
    # načteme existující klíče (pokud nějaké jsou) a přidáme nový, pokud tam ještě není
    existing_keys = set()
    if os.path.exists(ak_file):
        log.info(f" - Loading existing authorized_keys for user {username}.")
        try:
            with open(ak_file, "r") as f:
                for line in f:
                    existing_keys.add(line.strip())
        except Exception as e:
            log.error(f" < Failed to load existing authorized_keys file for user {username}: {e}")
            log.exception(e)
            return None
    else:
        log.info(f" - No existing authorized_keys file for user {username}. It will be created.")
    
    # přidáme nový klíč, pokud tam ještě není
    if public_key.strip() not in existing_keys:
        existing_keys.add(public_key.strip())
        
    try:    
        log.info(f" - Writing authorized_keys file for user {username}.")
        with open(ak_file, "w") as f:
            for key in existing_keys:
                f.write(key + "\n")
        pw = pwd.getpwnam(username)
        log.info(f" - Setting ownership and permissions for authorized_keys file of user {username}.")
        os.chown(ak_file, pw.pw_uid, pw.pw_gid)
        os.chmod(ak_file, 0o600)
        
        log.info(f" < Successfully wrote authorized_keys file for user {username} at {ak_file}.")        
    except Exception as e:
        log.error(f" < Failed to write authorized_keys file for user {username} at {ak_file}: {e}")
        log.exception(e)
        return None

    return ak_file

def ensureJail(username:str,testOnly:bool=False)->str|None:
    """Zajistí, že uživatel má vytvořený jail adresář a konfig
    Args:
        username (str): uživatelské jméno
        testOnly (bool): pokud je True, pouze otestuje existenci jail adresáře a neprovádí žádné změny
    Returns:
        str: cesta k jail adresáři
        None: pokud při chybě
    """
    if not testOnly:
        log.info(f"Ensuring jail directory for user {username}")
    homeDir=jhlp.getUserHome(username)
    if homeDir is None:
        if not testOnly:
            log.error(f" < Cannot determine home directory for user {username}.")
        return None
            
    jail_dir = os.path.join(homeDir, "__sftp__")
    try:
        if not os.path.exists(jail_dir):
            if testOnly:
                # log.info(f" - Jail directory {jail_dir} does not exist for user {username}, but testOnly is True. Not creating it.")
                return None
            log.info(f" - Jail directory {jail_dir} does not exist for user {username}. Creating it.")
            os.makedirs(jail_dir, exist_ok=True)
        else:
            if not testOnly:
                log.info(f" - Jail directory {jail_dir} already exists for user {username}.")
            else:
                return jail_dir
    except Exception as e:
        log.error(f" < Failed to create jail directory for user {username} at {jail_dir}: {e}")
        log.exception(e)
        return None
    try:
        # pw = pwd.getpwnam(username)
        # os.chown(jail_dir, pw.pw_uid, pw.pw_gid)
        os.chown(jail_dir, 0, 0)
        os.chmod(jail_dir, 0o755)
    except KeyError:
        raise RuntimeError(f"Cannot set ownership for jail directory, user {username} does not exist.")
    
    try:
        # vytvoříme nebo aktualizujeme sshd config pro uživatele
        x=__write_sshd_config(username, jail_dir)
        if x is None:
            log.error(f" < Failed to write sshd config for user {username}.")
            return None
    except Exception as e:
        log.error(f" < Failed to ensure sshd config for user {username}: {e}")
        log.exception(e)
        return None
    
    log.info(f" < Successfully ensured jail directory for user {username} at {jail_dir}.")
    return jail_dir

def validate_sshd_config()->bool:
    """Ověří aktuální sshd konfiguraci před zásahem do služby."""
    sshd_bin = which("sshd")
    if sshd_bin is None and os.path.isfile("/usr/sbin/sshd"):
        sshd_bin = "/usr/sbin/sshd"
    if sshd_bin is None:
        log.error(" < Cannot validate sshd config: sshd binary was not found.")
        return False

    try:
        proc = subprocess.run(
            [sshd_bin, "-t"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as e:
        log.error(f" < Failed to execute sshd config validation: {e}")
        return False

    if proc.returncode != 0:
        stderr = proc.stderr.decode(errors="replace").strip() if proc.stderr else f"return code {proc.returncode}"
        log.error(f" < sshd configuration validation failed: {stderr}")
        return False
    return True


def restart_sshd()->bool:
    """Restartuje sshd službu pouze po úspěšné validaci konfigurace.
    Returns:
        bool: True pokud byl restart úspěšný, False pokud došlo k chybě
    """
    log.info("Restarting sshd service")

    if not validate_sshd_config():
        log.error(" < Refusing to restart sshd with invalid configuration.")
        return False
    
    s = None
    for service_name in ("ssh", "sshd"):
        try:
            service = c_service(service_name)
        except Exception as e:
            log.debug(f" - Failed to initialize {service_name} service manager: {e}")
            continue
        if service.exists():
            s = service
            break

    if s is None:
        log.error(" < ssh/sshd service does not exist on this system.")
        return False
    # if not s.enabled(): # netestuejem, museli by jsme testovat 'ssh.socket' 
    #     log.info(" < sshd service is not enabled. Enabling it.")
    #     return False
    if s.running():
        log.info(f" - Restarting {s.fullName}.")
        if not s.restart():
            log.error(f" < Failed to restart {s.fullName}.")
            return False
    else:
        log.info(f" - {s.fullName} is not running. Starting it.")
        if not s.start():
            log.error(f" < Failed to start {s.fullName}.")
            return False
    return True

def generate_ssh_ed25519_keypair(comment: str = "default_user") -> Tuple[bool, Tuple[str, str] | str]:
    """Vygeneruje SSH key pair typu Ed25519.

    Args:
        comment: komentář na konec public key, např. uživatel nebo identifikátor

    Returns:
        při úspěchu:
            (True, (private_key_str, public_key_str))
        při chybě:
            (False, error_message)
    """
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
    except ImportError as e:
        return False, (
            "Library 'cryptography' is required for Ed25519 key generation. "
            f"Install it with 'pip install cryptography'. Error: {e}"
        )

    try:
        # vygenerování privátního klíče
        private_key = Ed25519PrivateKey.generate()

        # privátní klíč ve formátu OpenSSH
        private_key_str = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.OpenSSH,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")

        # veřejný klíč v OpenSSH public formátu: b"ssh-ed25519 AAAA..."
        public_key_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.OpenSSH,
            format=serialization.PublicFormat.OpenSSH,
        )
        public_key_str = public_key_bytes.decode("utf-8")

        if comment:
            public_key_str = f"{public_key_str} {comment}"

        return True, (private_key_str, public_key_str)

    except Exception as e:
        return False, f"Failed to generate Ed25519 SSH key pair: {e}"
