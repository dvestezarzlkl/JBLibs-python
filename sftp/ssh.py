import logging
import os
from pathlib import Path
import pwd
import re
from typing import Tuple

log = logging.getLogger("sshd")

"""Modul pro správu SSHD konfigurace pro SFTP uživatele.
Obsahuje funkce pro vytváření, mazání a úpravu SSHD konfiguračních souborů
pro jednotlivé SFTP uživatele, stejně jako pro správu jejich jail adresářů a SSH klíčů.

- možnost testOnly pro ensureJail - pouze otestuje existenci jail adresáře bez vytváření
- podpora odinstalace SSH klíče z authorized_keys souboru uživatele
"""

from ...JBLibs import helper as jhlp
from ..systemdService import c_service
from .. import sshd_config as sshd_cfg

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
    AuthenticationMethods publickey
    AuthorizedKeysFile {authKey}
    X11Forwarding no
    AllowTcpForwarding no
    PermitTunnel no
"""


def _safe_user(user: str) -> bool:
    return isinstance(user, str) and bool(_SAFE_USER_RE.fullmatch(user))


def _shared_paths() -> sshd_cfg.SshdConfigPaths:
    return sshd_cfg.SshdConfigPaths(
        main=Path(SSHD_CONFIG),
        dropin_dir=Path(SSHD_DIR),
    )


def detect_sshd_config_backend() -> str | None:
    """Compatibility wrapper over the shared capability-driven backend."""
    try:
        return sshd_cfg.detect_sshd_config_backend(paths=_shared_paths())
    except sshd_cfg.SshdConfigError as exc:
        log.error(f" < Cannot select SSHD config backend: {exc}")
        return None


def _effective_sshd_values(user: str) -> dict[str, str] | None:
    try:
        return sshd_cfg.effective_sshd_values(
            user,
            "127.0.0.1",
            paths=_shared_paths(),
        )
    except sshd_cfg.SshdConfigError as exc:
        log.error(f" < Effective sshd config probe failed: {exc}")
        return None


def validate_sftp_effective(user: str, jail: str, auth_key: str) -> bool:
    values = _effective_sshd_values(user)
    if values is None:
        return False
    expected = {
        "forcecommand": "internal-sftp",
        "chrootdirectory": jail,
        "passwordauthentication": "no",
        "authenticationmethods": "publickey",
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

    mutation = None
    try:
        mutation = sshd_cfg.apply_managed_config(
            f"sftp:{user}",
            f"sftp-{user}.conf",
            content,
            paths=_shared_paths(),
            legacy_markers=sshd_cfg.legacy_sftp_markers(user),
        )
        if not validate_sftp_effective(user, jail, auth_key):
            raise RuntimeError(
                "sshd -T -C did not expose the expected SFTP jail configuration."
            )
        log.info(
            f" < Effective SFTP sshd configuration for {user} verified "
            f"through {mutation.backend} backend."
        )
        return str(mutation.managed_path)
    except Exception as exc:
        log.error(f" < SFTP sshd update failed for {user}; rolling back: {exc}")
        if mutation is not None:
            try:
                sshd_cfg.restore_mutation(mutation)
                validate_sshd_config()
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

    mutation = None
    try:
        mutation = sshd_cfg.remove_managed_config(
            f"sftp:{user}",
            f"sftp-{user}.conf",
            paths=_shared_paths(),
            legacy_markers=sshd_cfg.legacy_sftp_markers(user),
        )
        if jhlp.userExists(user) and _effective_sshd_values(user) is None:
            raise RuntimeError(
                "sshd -T -C could not validate the effective configuration after removal."
            )
        log.info(f" < Successfully removed SysApps-managed SFTP sshd config for {user}.")
        return True
    except Exception as exc:
        log.error(f" < Failed to remove SFTP sshd config for {user}; rolling back: {exc}")
        if mutation is not None:
            try:
                sshd_cfg.restore_mutation(mutation)
                validate_sshd_config()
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
    """Compatibility wrapper over shared sshd configuration validation."""
    try:
        sshd_cfg.validate_sshd_config(paths=_shared_paths())
        return True
    except sshd_cfg.SshdConfigError as exc:
        log.error(f" < sshd configuration validation failed: {exc}")
        return False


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
    if not s.running():
        log.error(f" < {s.fullName} is not running after start/restart.")
        return False
    if not validate_sshd_config():
        log.error(" < sshd configuration failed validation after restart.")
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
