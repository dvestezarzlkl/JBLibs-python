from .lng.default import * 
from .helper import loadLng
loadLng()

import os, pwd, grp, re, subprocess, time
import subprocess
from libs.JBLibs.input import get_username, get_pwd_confirm, confirm, anyKey, get_input
from libs.JBLibs.helper import userExists,getLogger,getUserList
from libs.JBLibs.term import cls
from typing import Union,List

log = getLogger(__name__)     

class SystemUserGroupError(RuntimeError):
    """Raised when a system-user group operation cannot be performed safely."""


def _system_user_entry(username: str):
    name = str(username or "").strip()
    if not name or "/" in name or "\x00" in name:
        raise SystemUserGroupError(f"Invalid username: {username!r}")
    try:
        return pwd.getpwnam(name)
    except KeyError as exc:
        raise SystemUserGroupError(f"Unknown system user: {name}") from exc


def _system_group_entry(group_name: str):
    name = str(group_name or "").strip()
    if not name or "/" in name or "\x00" in name:
        raise SystemUserGroupError(f"Invalid group name: {group_name!r}")
    try:
        return grp.getgrnam(name)
    except KeyError as exc:
        raise SystemUserGroupError(f"Unknown system group: {name}") from exc


def get_user_groups(username: str) -> tuple[str, ...]:
    """Return deterministic primary + supplementary group membership."""
    entry = _system_user_entry(username)
    names: set[str] = set()
    try:
        for group in grp.getgrall():
            if group.gr_gid == entry.pw_gid or entry.pw_name in group.gr_mem:
                names.add(group.gr_name)
    except Exception as exc:
        raise SystemUserGroupError(
            f"Cannot inspect groups for {entry.pw_name}: {type(exc).__name__}"
        ) from exc
    return tuple(sorted(names))


def ensure_user_group(username: str, group_name: str) -> bool:
    """Ensure one supplementary/primary group membership.

    Returns True only when a mutation was performed.
    """
    entry = _system_user_entry(username)
    group = _system_group_entry(group_name)
    if group.gr_name in get_user_groups(entry.pw_name):
        return False
    try:
        subprocess.run(
            ["usermod", "-aG", group.gr_name, entry.pw_name],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemUserGroupError(
            f"Cannot add {entry.pw_name} to group {group.gr_name}: "
            f"{type(exc).__name__}"
        ) from exc
    return True


def remove_user_group(username: str, group_name: str) -> bool:
    """Remove one supplementary group membership.

    The primary group is never changed implicitly. Returns True only when a
    mutation was performed.
    """
    entry = _system_user_entry(username)
    group = _system_group_entry(group_name)
    if group.gr_gid == entry.pw_gid:
        raise SystemUserGroupError(
            f"Refusing to remove primary group {group.gr_name} "
            f"from {entry.pw_name}."
        )
    if group.gr_name not in get_user_groups(entry.pw_name):
        return False
    try:
        subprocess.run(
            ["gpasswd", "-d", entry.pw_name, group.gr_name],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemUserGroupError(
            f"Cannot remove {entry.pw_name} from group {group.gr_name}: "
            f"{type(exc).__name__}"
        ) from exc
    return True


def _local_group_record(database: str, name: str) -> list[str]:
    """Resolve the files NSS source only, not LDAP/AD or an arbitrary backend."""
    try:
        result = subprocess.run(
            ["getent", "-s", "files", database, name],
            check=True, capture_output=True, text=True, timeout=10,
        )
        records = [line.split(":") for line in result.stdout.splitlines()]
        expected_fields = 7 if database == "passwd" else 4
        if (
            len(records) != 1 or len(records[0]) != expected_fields
            or records[0][0] != name
        ):
            raise ValueError("Unexpected local account record")
        return records[0]
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemUserGroupError("Cannot verify local user/group record.") from exc


def set_user_primary_group(
    username: str, group_name: str, *, expected_uid: int,
    expected_gid: int, expected_target_gid: int,
) -> bool:
    """Explicit local primary-GID change with identity and membership read-back.

    This operation uses standard usermod -g semantics, including possible group
    ownership changes inside the user's home. It does not recursively chgrp
    outside that operation, create groups, or promise rollback of file ownership.
    Caller owns policy (sudo, managed accounts, protected groups), confirmation
    and runtime serialization. UID/GID 0, non-local records and stale identities
    are always refused. Existing explicit supplementary membership is verified.
    """
    entry = _system_user_entry(username)
    group = _system_group_entry(group_name)
    if not all(
        type(value) is int and value > 0
        for value in (expected_uid, expected_gid, expected_target_gid)
    ):
        raise SystemUserGroupError("Refusing UID/GID 0 or invalid group identity.")
    if (
        entry.pw_uid != expected_uid or entry.pw_gid != expected_gid
        or group.gr_gid != expected_target_gid
    ):
        raise SystemUserGroupError("Account or group identity changed.")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,126}[$]?", entry.pw_name):
        raise SystemUserGroupError("Invalid local account name.")
    try:
        local_user = _local_group_record("passwd", entry.pw_name)
        local_group = _local_group_record("group", group.gr_name)
        if (
            (int(local_user[2]), int(local_user[3]), local_user[5])
            != (entry.pw_uid, entry.pw_gid, entry.pw_dir)
            or int(local_group[2]) != group.gr_gid
        ):
            raise SystemUserGroupError("Local and effective identities differ.")
        if group.gr_gid == entry.pw_gid:
            return False
        memberships = frozenset(
            (g.gr_name, g.gr_gid) for g in grp.getgrall()
            if entry.pw_name in g.gr_mem
        )
        # Numeric GID and an explicitly validated username are passed as argv.
        subprocess.run(
            ["usermod", "-g", str(group.gr_gid), entry.pw_name],
            check=True, capture_output=True, text=True,
        )
        after = _system_user_entry(entry.pw_name)
        after_local = _local_group_record("passwd", entry.pw_name)
        after_memberships = frozenset(
            (g.gr_name, g.gr_gid) for g in grp.getgrall()
            if entry.pw_name in g.gr_mem
        )
        # shadow-utils may remove a redundant explicit membership of the new
        # primary GID. Verify that every other explicit membership is unchanged.
        if (
            after.pw_uid != entry.pw_uid or after.pw_gid != group.gr_gid
            or after.pw_dir != entry.pw_dir
            or (int(after_local[2]), int(after_local[3]), after_local[5])
            != (entry.pw_uid, group.gr_gid, entry.pw_dir)
            or {g for g in after_memberships if g[1] != group.gr_gid}
            != {g for g in memberships if g[1] != group.gr_gid}
            or _system_group_entry(group.gr_name).gr_gid != group.gr_gid
        ):
            raise SystemUserGroupError("Primary group change could not be verified; inspect live account.")
        return True
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemUserGroupError(
            "Primary group change failed; inspect live account and home ownership."
        ) from exc


class SystemUserLifecycleError(RuntimeError):
    """Raised when a non-interactive system-user lifecycle step is unsafe."""


_SYSTEM_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")


def _lifecycle_username(username: str) -> str:
    name = str(username or "").strip()
    if not _SYSTEM_USERNAME_RE.fullmatch(name):
        raise SystemUserLifecycleError(f"Invalid managed username: {username!r}")
    if name == "root":
        raise SystemUserLifecycleError("Refusing managed lifecycle for root.")
    return name


def _lifecycle_absolute_path(value: str, label: str) -> str:
    raw = str(value or "").strip()
    if not raw or "\x00" in raw or "\n" in raw:
        raise SystemUserLifecycleError(f"Invalid {label}.")
    normalized = os.path.normpath(raw)
    if not os.path.isabs(normalized) or normalized == "/":
        raise SystemUserLifecycleError(f"{label} must be an absolute non-root path.")
    return normalized


def create_locked_system_user(
    username: str,
    *,
    home: str,
    shell: str = "/bin/bash",
    comment: str = "",
) -> bool:
    """Create only a new login account with an explicitly locked password.

    The caller must provide a dedicated, currently absent home path. Existing
    accounts are never adopted or modified. argv-only useradd is used and the
    passwd entry is verified after creation.
    """
    name = _lifecycle_username(username)
    home_path = _lifecycle_absolute_path(home, "home")
    shell_path = _lifecycle_absolute_path(shell, "shell")
    note = str(comment or "")
    if any(ch in note for ch in ("\x00", "\n", "\r", ":")) or len(note) > 128:
        raise SystemUserLifecycleError("Invalid user comment.")

    try:
        existing = pwd.getpwnam(name)
    except KeyError:
        existing = None
    if existing is not None:
        raise SystemUserLifecycleError(
            f"Refusing to adopt existing system user: {name}"
        )
    if os.path.lexists(home_path):
        raise SystemUserLifecycleError(
            f"Refusing to create user over existing home path: {home_path}"
        )

    args = [
        "useradd",
        "--create-home",
        "--home-dir",
        home_path,
        "--shell",
        shell_path,
        "--password",
        "!",
    ]
    if note:
        args.extend(["--comment", note])
    args.append(name)
    try:
        subprocess.run(
            args,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemUserLifecycleError(
            f"Cannot create locked system user {name}: {type(exc).__name__}"
        ) from exc

    try:
        entry = pwd.getpwnam(name)
    except KeyError as exc:
        raise SystemUserLifecycleError(
            f"Created system user {name} is missing from passwd database."
        ) from exc
    if (
        entry.pw_uid == 0
        or entry.pw_name != name
        or os.path.normpath(entry.pw_dir) != home_path
        or os.path.normpath(entry.pw_shell) != shell_path
    ):
        raise SystemUserLifecycleError(
            f"Created system user {name} does not match requested identity."
        )
    return True


def remove_system_user(
    username: str,
    *,
    expected_home: str,
    remove_home: bool = True,
) -> bool:
    """Remove exactly one expected non-root account.

    Missing accounts are already converged and return False. Existing accounts
    must match the caller-provided home path before userdel is allowed.
    """
    if not isinstance(remove_home, bool):
        raise TypeError("remove_home must be bool")
    name = _lifecycle_username(username)
    home_path = _lifecycle_absolute_path(expected_home, "expected_home")
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        return False

    if entry.pw_uid == 0:
        raise SystemUserLifecycleError("Refusing to remove UID 0 account.")
    if os.path.normpath(entry.pw_dir) != home_path:
        raise SystemUserLifecycleError(
            f"Refusing to remove {name}: home does not match expected path."
        )
    if remove_home and os.path.lexists(home_path) and os.path.islink(home_path):
        raise SystemUserLifecycleError(
            f"Refusing to remove symlinked home path: {home_path}"
        )

    args = ["userdel"]
    if remove_home:
        args.append("--remove")
    args.append(name)
    try:
        subprocess.run(
            args,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemUserLifecycleError(
            f"Cannot remove system user {name}: {type(exc).__name__}"
        ) from exc

    try:
        pwd.getpwnam(name)
    except KeyError:
        return True
    raise SystemUserLifecycleError(
        f"System user {name} still exists after userdel."
    )


def expire_system_user(username: str) -> bool:
    """Disable an existing non-root account independently of password auth.

    Uses shadow account expiration (usermod --expiredate 1), which disables the
    account itself rather than merely prefixing the password hash. Missing
    accounts are already converged and return False. Existing UID0 accounts are
    refused even when their login name is not "root".
    """
    name = _lifecycle_username(username)
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        return False
    if entry.pw_uid == 0:
        raise SystemUserLifecycleError("Refusing to expire UID 0 account.")
    try:
        subprocess.run(
            ["usermod", "--expiredate", "1", name],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemUserLifecycleError(
            f"Cannot expire system user {name}: {type(exc).__name__}"
        ) from exc
    return True

def terminate_system_user_sessions(
    username: str,
    *,
    grace_seconds: float = 1.0,
) -> bool:
    """Terminate logind sessions and all remaining processes for one account.

    This is a generic lifecycle cleanup primitive for short-lived managed
    accounts. It never targets root/UID0. loginctl terminate-user is attempted
    first so session cgroups (including privileged children that still belong
    to the login session) are stopped. A numeric-UID TERM/KILL fallback is then
    verified with pgrep. Missing users are already converged.
    """
    name = _lifecycle_username(username)
    if isinstance(grace_seconds, bool) or not isinstance(
        grace_seconds, (int, float)
    ):
        raise TypeError("grace_seconds must be a number")
    delay = float(grace_seconds)
    if not 0 <= delay <= 10:
        raise SystemUserLifecycleError(
            "grace_seconds must be between 0 and 10 seconds."
        )

    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        return False
    if entry.pw_uid == 0:
        raise SystemUserLifecycleError(
            "Refusing to terminate sessions for UID 0 account."
        )
    uid = str(int(entry.pw_uid))

    try:
        subprocess.run(
            ["loginctl", "terminate-user", name],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except OSError:
        pass

    def _signal(signal_name: str) -> None:
        try:
            result = subprocess.run(
                ["pkill", f"-{signal_name}", "-u", uid],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except OSError as exc:
            raise SystemUserLifecycleError(
                f"Cannot signal processes for {name}: {type(exc).__name__}"
            ) from exc
        if result.returncode not in {0, 1}:
            raise SystemUserLifecycleError(
                f"Cannot signal processes for {name}: pkill returned "
                f"{result.returncode}."
            )

    def _has_processes() -> bool:
        try:
            result = subprocess.run(
                ["pgrep", "-u", uid],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except OSError as exc:
            raise SystemUserLifecycleError(
                f"Cannot verify processes for {name}: {type(exc).__name__}"
            ) from exc
        if result.returncode == 0:
            return True
        if result.returncode == 1:
            return False
        raise SystemUserLifecycleError(
            f"Cannot verify processes for {name}: pgrep returned "
            f"{result.returncode}."
        )

    _signal("TERM")
    if delay:
        time.sleep(delay)
    if _has_processes():
        _signal("KILL")
        if delay:
            time.sleep(min(delay, 1.0))
        if _has_processes():
            raise SystemUserLifecycleError(
                f"Processes for {name} remain after termination."
            )
    return True


class sshMng:
    # kam ukládat per-user ssh policy
    SSHD_D_DIR = "/etc/ssh/sshd_config.d"
    SSHD_USER_PREFIX = "90-jb-user-"
    # kam ukládat per-user sudo policy
    SUDOERS_D_DIR = "/etc/sudoers.d"
    SUDO_USER_PREFIX = "90-jb-user-"    
    
    
    @staticmethod
    def getUserHome(username:str)->str|None:
        """Získá domovský adresář uživatele.
        Args:
            username (str): uživatelské jméno
        Returns:
            str|None: cesta k domovskému adresáři nebo None pokud uživatel neexistuje
        """
        try:
            pw = pwd.getpwnam(username)
        except KeyError:
            return None
        return pw.pw_dir

    @staticmethod
    def getUserShell(username:str)->str|None:
        """Return the configured login shell for a system user."""
        try:
            return pwd.getpwnam(username).pw_shell or None
        except KeyError:
            return None

    @staticmethod
    def userUsesBash(username:str)->bool:
        """True when the user's configured login shell is Bash."""
        shell = sshMng.getUserShell(username)
        return bool(shell) and os.path.basename(shell) == "bash"

    @staticmethod
    def setUserShell(username:str, shell:str="/bin/bash")->Union[str, None]:
        """Set a system user's login shell. Returns an error string on failure."""
        if not userExists(username):
            return f"System user does not exist: {username}"
        if not isinstance(shell, str) or not os.path.isabs(shell) or not os.path.isfile(shell):
            return f"Invalid login shell: {shell}"
        try:
            subprocess.run(['usermod', '-s', shell, username], check=True)
        except (OSError, subprocess.CalledProcessError) as e:
            log.error(f"Error changing login shell for user {username} to {shell}: {e}", exc_info=True)
            return f"Error changing login shell for user {username}: {e}"
        return None

    @staticmethod
    def getFilePath_auth(username, check:bool=False) -> Union[str, None]:
        """
        Vrací cestu k souboru authorized_keys pro zadaného uživatele
        
        Parameters:
            username (str): jméno uživatele
            check (bool): pokud True, tak vrací cestu pouze pokud soubor existuje
            
        Returns:
            str: cesta k souboru authorized_keys
            None: pokud soubor neexistuje
        """
        x = os.path.join(sshMng.getUserHome(username), ".ssh", "authorized_keys")
        return x if not check or os.path.isfile(x) else None
    
    @staticmethod
    def getDirPath_ssh(username, check:bool=False) -> Union[str, None]:
        """
        Vrací cestu k adresáři .ssh pro zadaného uživatele
        
        Parameters:
            username (str): jméno uživatele
            check (bool): pokud True, tak vrací cestu pouze pokud adresář existuje
            
        Returns:
            str: cesta k adresáři .ssh
            None: pokud adresář neexistuje
        """
        x= os.path.join(sshMng.getUserHome(username), ".ssh")
        return x if not check or os.path.isdir(x) else None
    
    @staticmethod
    def getDirPath_sshManager(username, check:bool=False) -> Union[str, None]:
        """
        Vrací cestu k adresáři sshManager pro zadaného uživatele
        
        Parameters:
            username (str): jméno uživatele
            check (bool): pokud True, tak vrací cestu pouze pokud adresář existuje
            
        Returns:
            str: cesta k adresáři sshManager
            None: pokud adresář neexistuje
        """
        x= os.path.join(sshMng.getDirPath_ssh(username), "sshManager")
        return x if not check or os.path.isdir(x) else None
    
    @staticmethod
    def createSysUser(*, before_create=None, after_password=None):
        """
        Create a new system user.
        """
        
        username = get_username(f"{TXT_SSH_MNG_001}: ",True)
        if not username:
            return TXT_ABORTED

        username = username.strip()
        if userExists(username):
            print(TXT_SSH_MNG_002.format(name=username))
            anyKey()
            return TXT_ABORTED

        if before_create is not None:
            if error := before_create(username):
                return error
        pwd = get_pwd_confirm(f"{TXT_SSH_MNG_005}: ")
        if not pwd:
            return TXT_ABORTED

        try:
            # Vytváření systémového uživatele
            log.debug(TXT_SSH_MNG_003.format(name=username))
            subprocess.run(['useradd', '-m', '-s', '/bin/bash', username], check=True)
            subprocess.run(['chpasswd'], input=f"{username}:{pwd}", text=True, check=True)

            # Nastavení SSH adresáře
            sshMng.repairSshFile(username)

            if after_password is not None:
                if error := after_password(username, pwd):
                    return error
            print(TXT_SSH_MNG_004.format(name=username))
        except subprocess.CalledProcessError as e:
            log.error(f"Error creating user {username}: {e}", exc_info=True)
            return f"{TXT_ERROR_OCCURRED}: {e}"
        
        print(TXT_SSH_MNG_006)
        anyKey()
    
    @staticmethod
    def repairSshFile(username) -> bool:
        """
        Funkce opraví adresář .ssh a soubor authorized_keys pro zadaného uživatele.
        1. Pokud neexistuje adresář .ssh, vytvoří ho
        2. Pokud neexistuje soubor authorized_keys, vytvoří ho
        3. Pokud neexistuje adresář sshManager, vytvoří ho
        4. Nastaví vlastníka a práva na adresář .ssh a soubor authorized_keys        
        """
        ssh_dir = sshMng.getDirPath_ssh(username)
        ssh_manager_dir = sshMng.getDirPath_sshManager(username)
        authorized_keys = sshMng.getFilePath_auth(username)

        try:
            # Vytvoření adresáře .ssh, sshManager a souboru authorized_keys pokud neexistují
            os.makedirs(ssh_dir, mode=0o700, exist_ok=True)
            os.makedirs(ssh_manager_dir, mode=0o700, exist_ok=True)
            if not sshMng.getFilePath_auth(username,True):
                open(authorized_keys, 'a').close()
            
            # Nastavení vlastníka a práv
            subprocess.run(['chown', '-R', f"{username}:{username}", ssh_dir], check=True)
            subprocess.run(['chmod', '700', ssh_dir], check=True)
            subprocess.run(['chmod', '700', ssh_manager_dir], check=True)
            subprocess.run(['chmod', '600', authorized_keys], check=True)
        except Exception as e:
            log.error(f"{TXT_SSH_MNG_007} {username}: {e}", exc_info=True)
            raise    
    
    @staticmethod
    def certExists(username:str,certName:str) -> bool:
        """
        Kontroluje, zda certifikáty pro uživatele již existují v sshManager adresáři
        
        Parameters:
            username (str): jméno uživatele
            certName (str): název certifikátu, tj jméno souboru bez přípony
            
        Returns:
            bool: True pokud certifikáty existují
        """
        ssh_manager_dir = sshMng.getDirPath_sshManager(username,True)
        if not ssh_manager_dir:            
            return False
        private_key = os.path.join(ssh_manager_dir, certName)
        public_key = f"{private_key}.pub"
        return os.path.isfile(private_key) and os.path.isfile(public_key)
    
    @staticmethod
    def createCert(username:str)->Union[str, None]:
        """
        Vytvoří pár SSH klíčů pro uživatele a uloží je do adresáře sshManager
        
        Parameters:
            username (str): jméno uživatele
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        if not (ssh_manager_dir:=sshMng.getDirPath_sshManager(username,True)):
            log.error(f"SSH Manager directory for user {username} does not exist.")
            return TXT_SSH_MNG_008
        
        cert_name = get_input(f"{TXT_SSH_MNG_010}: ").strip()
        cert_name += "_key"
        private_key = os.path.join(ssh_manager_dir, f"{cert_name}")
        public_key = f"{private_key}.pub"
        
        if sshMng.certExists(username, cert_name):
            log.error(f"Certificate for user {username} already exists.")
            return TXT_SSH_MNG_009.format(key=cert_name)
        
        pwd=None
        if confirm(TXT_SSH_MNG_011):
            pwd = get_pwd_confirm(f"{TXT_SSH_MNG_005}: ")
            if not pwd:
                return TXT_ABORTED
        
        try:           
            # Vytvoření SSH klíče pomocí ssh-keygen
            cmd = [
                'ssh-keygen', '-t', 'rsa', '-b', '2048', '-f', private_key
            ]
            if pwd:
                cmd += ['-N', pwd]
            else:
                cmd += ['-N', '']

            subprocess.run(cmd, check=True)            
            
            # Nastavení vlastníka a práv
            subprocess.run(['chown', f"{username}:{username}", private_key, public_key], check=True)
            subprocess.run(['chmod', '600', private_key], check=True)
            subprocess.run(['chmod', '644', public_key], check=True)
            print(TXT_SSH_MNG_012.format(name=username, cert=cert_name))                  
            anyKey()
        except subprocess.CalledProcessError as e:
            log.error(f"Error creating SSH key for user {username}: {e}", exc_info=True)
            raise
        return None
    
    @staticmethod
    def deleCert(userName:str, certName:str)->Union[str, None]:
        """Smazání certifikátu z sshManager adresáře uživatele
        
        Parameters:
            userName (str): jméno uživatele
            certName (str): název certifikátu, tj jméno souboru bez přípony
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        if not (ssh_manager_dir:=sshMng.getDirPath_sshManager(userName,True)):
            log.error(f"SSH Manager directory for user {userName} does not exist.")
            return TXT_SSH_MNG_014
        
        if confirm(TXT_SSH_MNG_013.format(name=userName, cert=certName)):            
            if (e:=sshMng.delKey(userName, certName, False, True)):
                return e
                        
            private_key = os.path.join(ssh_manager_dir, f"{certName}")
            public_key = f"{private_key}.pub"
            
            if not os.path.isfile(private_key):
                print(TXT_SSH_MNG_015.format(key=private_key))
            
            if not os.path.isfile(public_key):
                print(TXT_SSH_MNG_016.format(key=public_key))
            
            try:
                if os.path.isfile(private_key):
                    os.remove(private_key)
                if os.path.isfile(public_key):
                    os.remove(public_key)
                print(TXT_SSH_MNG_017.format(name=userName, cert=certName))
                anyKey()
            except Exception as e:
                log.error(f"Error deleting certificate for user {userName}: {e}", exc_info=True)
                return TXT_SSH_MNG_018
        return None

    @staticmethod
    def _validate_ssh_private_key(key_text: str) -> tuple[bool, bool]:
        """
        Validuje SSH privátní klíč.
        Returns:
            (is_valid, is_encrypted)
        """
        import tempfile, subprocess, os

        path = None
        try:
            with tempfile.NamedTemporaryFile("w", delete=False) as f:
                f.write(key_text)
                path = f.name

            os.chmod(path, 0o600)

            subprocess.run(
                ["ssh-keygen", "-yf", path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )

            # ssh-keygen -y prošlo => validní a NEencrypted
            return True, False

        except subprocess.CalledProcessError:
            # ssh-keygen selhalo:
            # - buď encrypted
            # - nebo neplatný formát
            #
            # Rozlišení řešíme níž
            return True, True

        except Exception:
            # sem padne cokoliv jiného (IO, FS, práva…)
            return False, False

        finally:
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
                
    @staticmethod
    def _validate_ssh_public_key(key_text: str) -> bool:
        """Accept one bare OpenSSH public line, with or without a trailing comment."""
        from .ssh_security import parse_authorized_key_line

        line = key_text.strip()
        fields = line.split(maxsplit=2)
        if len(fields) < 2 or not line.replace("\t", " ").isprintable():
            return False
        # A comment is arbitrary text, not an authorized_keys option or a shell expression.
        key = parse_authorized_key_line(" ".join(fields[:2]))
        if not key or not key.valid or key.options or key.key_type != fields[0]:
            return False
        try:
            result = subprocess.run(
                ["ssh-keygen", "-lf", "-"], input=(line + "\n").encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    @staticmethod
    def _store_imported_key(parent: int, name: str, line: str, user: pwd.struct_passwd) -> None:
        """Create the manager's public-only pair exclusively in the pinned directory."""
        from .managed_fs import _leaf_stat

        files = (
            (name, b"DUMMY PRIVATE KEY - IMPORTED PUBLIC KEY ONLY\n", 0o600),
            (name + ".pub", (line + "\n").encode("utf-8"), 0o644),
        )
        created: list[tuple[str, os.stat_result]] = []
        try:
            for leaf, content, mode in files:
                fd = os.open(leaf, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=parent)
                with os.fdopen(fd, "wb") as stream:
                    created.append((leaf, os.fstat(fd)))
                    stream.write(content)
                    stream.flush()
                    os.fchown(fd, user.pw_uid, user.pw_gid)
                    os.fchmod(fd, mode)
                    os.fsync(fd)
            os.fsync(parent)
        except BaseException:
            for leaf, original in reversed(created):
                current = _leaf_stat(parent, leaf)
                if current is not None and os.path.samestat(current, original):
                    os.unlink(leaf, dir_fd=parent)
            raise

    @staticmethod
    def import_certificate(username: str) -> str | None:
        """Import one public key into sshManager without enabling SSH access."""
        from .managed_fs import ManagedFsError, _leaf_stat, _managed_path, _open_parent

        keyname = get_input(
            TXT_INP_PUB_KEY_KEYNAME, titleNote=TXT_KEY_IMPORT_HEADER_TXT, accept_empty=False,
            rgx=r"^[a-zA-Z0-9_-]+$", maxLen=251, errTx=TXT_INP_PUB_KEY_KEYNAME_ERR,
        )
        if not keyname:
            return TXT_ABORTED

        try:
            user = pwd.getpwnam(username)
            directory = sshMng.getDirPath_sshManager(username, True)
            if not directory or directory != os.path.join(user.pw_dir, ".ssh", "sshManager"):
                return TXT_SSH_MNG_008
            with _open_parent(_managed_path(os.path.join(directory, keyname))) as (parent, name):
                if any(_leaf_stat(parent, leaf) is not None for leaf in (name, name + ".pub")):
                    return TXT_SSH_MNG_009.format(key=name)
                key_data = get_input(
                    TXT_INP_PUB_KEY_STREAM, titleNote=TXT_INP_PUB_KEY_STREAM_INLINE_TXT,
                    accept_empty=False, rgx=sshMng._validate_ssh_public_key,
                    errTx=TXT_INP_PUB_KEY_STREAM_FORMAT_ERR,
                )
                if not key_data:
                    return TXT_ABORTED
                current = pwd.getpwnam(username)
                if ((current.pw_uid, current.pw_gid, current.pw_dir) != (user.pw_uid, user.pw_gid, user.pw_dir)
                        or not os.path.samestat(os.fstat(parent), os.stat(directory, follow_symlinks=False))):
                    return TXT_INP_PUB_KEY_CHANGED
                sshMng._store_imported_key(parent, name, key_data.strip(), user)
        except FileExistsError:
            return TXT_SSH_MNG_009.format(key=keyname)
        except (ManagedFsError, OSError, KeyError) as error:
            log.error("SSH key import failed for %s (%s)", username, type(error).__name__)
            return TXT_INP_PUB_KEY_WRITE_ERR

        print(TXT_INP_PUB_KEY_SUCC_IMPORT.format(name=username, cert=keyname))
        anyKey()
        return None

    @staticmethod
    def checkKeyIncluded(username, fileName) -> bool:
        """
        Kontroluje, zda klíč s daným názvem je přítomen v authorized_keys souboru
        
        Parameters:
            username (str): jméno uživatele
            fileName (str): název klíče, tzn jméno souboru bez přípony
            
        Returns:
            bool: True pokud klíč existuje v authorized_keys
        """
        if not (authorized_keys := sshMng.getFilePath_auth(username, True)):
            return False
        
        # read public key do var for comparison
        if not (pub := sshMng.getDirPath_sshManager(username,True)):
            return False
        
        pub = os.path.join(pub, f"{fileName}.pub")
        if not os.path.isfile(pub):
            return False
        
        pub = open(pub, 'r').read().strip()
        
        with open(authorized_keys, 'r') as f:
            keys = f.readlines()
            keys = [key.strip() for key in keys]
            for key in keys:
                if pub == key:
                    return True
        return False
    
    @staticmethod
    def addKey(username, fileName) -> Union[str, None]:
        """
        Přidá klíč do authorized_keys, pokud tam ještě není
        
        Parameters:
            username (str): jméno uživatele
            fileName (str): název klíče
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        if sshMng.checkKeyIncluded(username, fileName):
            return TXT_SSH_MNG_019
        
        if not (ssh_manager_dir := sshMng.getDirPath_sshManager(username, True)):
            return TXT_SSH_MNG_020
        
        public_key_path = os.path.join(ssh_manager_dir, f"{fileName}.pub")
        if not os.path.isfile(public_key_path):
            return TXT_SSH_MNG_021.format(key_path=public_key_path)
        
        with open(public_key_path, 'r') as key_file:
            public_key = key_file.read().strip()
        
        authorized_keys = sshMng.getFilePath_auth(username)
        with open(authorized_keys, 'a') as f:
            f.write(public_key + '\n')
        
        print(TXT_SSH_MNG_022.format(key=fileName, name=username))
        anyKey()
        return None
    
    @staticmethod
    def delKey(username:str, fileName:str, any_key:bool=True,ignoreKeyNotIncluded=False) -> Union[str, None]:
        """
        Smaže klíč z authorized_keys, pokud je přítomen
        
        Parameters:
            username (str): jméno uživatele
            fileName (str): název klíče
            any_key (bool): pokud True, zobrazí se zpráva pro stisknutí klávesy
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        
        # read public key do var for comparison
        if not (pub := sshMng.getDirPath_sshManager(username,True)):
            return TXT_SSH_MNG_023
        
        if not (authorized_keys := sshMng.getFilePath_auth(username)):
            return TXT_SSH_MNG_024.format(name=username)
        
        pub = os.path.join(pub, f"{fileName}.pub")
        if not os.path.isfile(pub):
            return TXT_SSH_MNG_025.format(pub=pub)
        
        pub = open(pub, 'r').read().strip()
        
        with open(authorized_keys, 'r') as f:
            keys = f.readlines()
        keys = [key.strip() for key in keys]
        l=len(keys)
        keys = [k for k in keys if k != pub ]
        key_found = len(keys) != l
        
        keys = "\n".join(keys)
        with open(authorized_keys, 'w') as f:
            f.write(keys)
        
        if key_found:
            print(TXT_SSH_MNG_026.format(key=fileName, name=username))
            if any_key:
                anyKey()
            return None
        else:
            if ignoreKeyNotIncluded:
                return None
            return TXT_SSH_MNG_027.format(key=fileName, name=username)
            
    @staticmethod
    def getKeyList(username) -> Union['listKeyRow', None]:
        """
        Vypíše klíče z authorized_keys
        
        Parameters:
            username (str): jméno uživatele
            
        Returns:
            str: obsah authorized_keys
            None: pokud neexistuje
        """
        
        if not (d := sshMng.getDirPath_sshManager(username,True)):
            return None

        lst = os.listdir(d)
        # Vytvoření seznamu klíčů
        keys = []
        for f in lst:
            if f.endswith('.pub'):
                keys.append(listKeyRow(f[:-4], username))        
        return keys

    @staticmethod
    def showKey(username:str, fileName:str, clear:bool=True)->Union[str, None]:
        """
        Vypíše obsah klíče, public key, tento je na serveru pro ověření
        
        Parameters:
            username (str): jméno uživatele
            fileName (str): název klíče
        """
        cls()
        if not (d := sshMng.getDirPath_sshManager(username)):
            return TXT_SSH_MNG_028.format(name=username)
        
        public_key_path = os.path.join(d, f"{fileName}.pub")
        if not os.path.isfile(public_key_path):
            return TXT_SSH_MNG_029.format(key_path=public_key_path)
        
        with open(public_key_path, 'r') as f:
            print(f.read())
            
        anyKey()
        return None
    
    @staticmethod
    def showCert(username:str, fileName:str, clear:bool=True)->Union[str, None]:
        """
        Vypíše obsah certifikátu, tento je potřebný pro klienta který se bude připojovat
        
        Parameters:
            username (str): jméno uživatele
            fileName (str): název klíče
        """
        cls()
        if not (d := sshMng.getDirPath_sshManager(username)):
            return TXT_SSH_MNG_030.format(name=username)
        
        private_key_path = os.path.join(d, f"{fileName}")
        if not os.path.isfile(private_key_path):
            return TXT_SSH_MNG_031.format(key_path=private_key_path)
        
        with open(private_key_path, 'r') as f:
            print(f.read())
            
        anyKey()
        return None
    
    @staticmethod
    def changeSystemUserPwd(username: str, *, after_password=None) -> Union[str, None]:
        """
        Změní heslo systémového uživatele
        
        Parameters:
            username (str): jméno uživatele
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        # Zachovej explicitní lock stav. chpasswd může přepsáním shadow hashe
        # zamčený účet odemknout, což nesmí být vedlejší efekt změny hesla.
        from .ssh_security import password_state
        was_locked = password_state(username).locked is True

        # Získání nového hesla od uživatele
        pwd = get_pwd_confirm(f"{TXT_SSH_MNG_032}: ")
        if not pwd:
            return TXT_ABORTED
        
        try:
            # Použití chpasswd pro změnu hesla uživatele
            subprocess.run(['chpasswd'], input=f"{username}:{pwd}", text=True, check=True)
        except (OSError, subprocess.CalledProcessError) as e:
            log.error(
                TXT_SSH_MNG_034.format(name=username, e=e),
                exc_info=True
            )
            return TXT_ERROR_OCCURRED

        if was_locked:
            if (error := sshMng.lockSystemUserPwd(username)):
                log.error(
                    "Password for %s changed but the previous lock state could not be restored.",
                    username,
                )
                return error

        if after_password is not None:
            if error := after_password(username, pwd):
                return error
        print(TXT_SSH_MNG_033.format(name=username))
        anyKey()
        return None
       
    @staticmethod
    def setSystemUserPwdLocked(
        username: str,
        locked: bool = True,
    ) -> Union[str, None]:
        """Lock or unlock the Unix password hash for an existing system user.

        Locking uses passwd -l. It does not remove SSH keys and it does not
        edit sshd PasswordAuthentication policy. Unlocking uses passwd -u;
        the system command will fail safely when no usable password hash exists.

        Returns an error string on failure and None on success.
        """
        if not userExists(username):
            return TXT_ERROR_OCCURRED
        if not isinstance(locked, bool):
            raise TypeError("locked must be bool")
        action = "-l" if locked else "-u"
        try:
            subprocess.run(
                ["passwd", action, username],
                check=True,
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.CalledProcessError) as e:
            log.error(
                "Error %s Unix password for user %s: %s",
                "locking" if locked else "unlocking",
                username,
                e,
                exc_info=True,
            )
            return TXT_ERROR_OCCURRED
        return None

    @staticmethod
    def lockSystemUserPwd(username: str) -> Union[str, None]:
        """Lock the Unix password hash while preserving SSH-key access."""
        return sshMng.setSystemUserPwdLocked(username, True)

    @staticmethod
    def unlockSystemUserPwd(username: str) -> Union[str, None]:
        """Unlock an existing Unix password hash."""
        return sshMng.setSystemUserPwdLocked(username, False)

    @staticmethod
    def add_sudo_privileges(username)->Union[str, None]:
        """Přidá uživateli sudo práva
        
        Parameters:
            username (str): jméno uživatele
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        x=sshMng.is_sudoer(username)
        if isinstance(x,str):
            return x
        elif x:
            return None
        try:
            subprocess.run(['usermod', '-aG', 'sudo', username], check=True)            
            return None
        except subprocess.CalledProcessError as e:
            log.error(f"Error adding user {username} to sudo group: {e}", exc_info=True)
            return TXT_ERROR_OCCURRED
    
    def remove_sudo_privileges(username:str)->Union[str, None]:
        """Odebere uživateli sudo práva
        
        Parameters:
            username (str): jméno uživatele
            
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        x=sshMng.is_sudoer(username)
        if isinstance(x,str):
            return x
        elif not x:
            return None
        try:
            subprocess.run(['sudo', 'deluser', username, 'sudo'], check=True)
            return None
        except subprocess.CalledProcessError as e:
            log.error(f"Chyba při odebírání uživatele ze skupiny sudo: {e}", exc_info=True)
            return TXT_ERROR_OCCURRED
        

    @staticmethod
    def _run(cmd:list[str]) -> tuple[int,str,str]:
        """Spustí příkaz a vrátí návratový kód, stdout a stderr.
        
        Args:
            cmd (list[str]): příkaz a jeho argumenty jako seznam
            
        Returns:
            tuple[int,str,str]: (returncode, stdout, stderr)
        """
        
        p = subprocess.run(cmd, capture_output=True, text=True)
        return p.returncode, p.stdout or "", p.stderr or ""

    # ---------- SUDO state ----------
    @staticmethod
    def is_sudoer(username: str) -> bool:
        """True, pokud uživatel patří do sudo (sekundárně nebo primárně).
        
        Args:
            username (str): uživatelské jméno
        Returns:
            bool: True pokud je uživatel sudoer, jinak False
        """
        try:
            # primární group
            primary_gid = pwd.getpwnam(username).pw_gid
            primary_group = grp.getgrgid(primary_gid).gr_name
            if primary_group == "sudo":
                return True

            # sekundární group membership
            sudo_gr = grp.getgrnam("sudo")
            return username in sudo_gr.gr_mem
        except KeyError:
            # user nebo group neexistuje
            return False

    @staticmethod
    def _sudo_nopasswd_path(username: str) -> str:
        """Cesta k sudoers.d souboru pro NOPASSWD pravidlo uživatele.
        Args:
            username (str): uživatelské jméno
        Returns:
            str: cesta k souboru
        """        
        return os.path.join(sshMng.SUDOERS_D_DIR, f"{sshMng.SUDO_USER_PREFIX}{username}-nopasswd")

    @staticmethod
    def has_sudo_nopasswd(username: str) -> bool:
        """True, pokud má uživatel NOPASSWD pravidlo v sudoers.d.
        Args:
            username (str): uživatelské jméno
        Returns:
            bool: True pokud má NOPASSWD pravidlo, jinak False
        """
        return os.path.isfile(sshMng._sudo_nopasswd_path(username))

    @staticmethod
    def enforce_sudo_nopasswd(username: str, enable: bool) -> str|None:
        """
        Vytvoří nebo odstraní NOPASSWD pravidlo v sudoers.d pro uživatele.
        
        Args:
            username (str): uživatelské jméno
            enable (bool): True pro vytvoření NOPASSWD pravidla, False pro odstranění            
                enable=True  -> vytvoří NOPASSWD jen pokud je user sudoer, jinak odstraní
                enable=False -> vždy odstraní
        Returns:
            str|None: chyba, pokud došlo k chybě, jinak None
        """
        path = sshMng._sudo_nopasswd_path(username)

        def _remove():
            if os.path.exists(path):
                try:
                    os.remove(path)
                except Exception as e:
                    return f"{TXT_ERROR_OCCURRED}: {e}"
            return None

        if not enable:
            return _remove()

        # enable == True
        if not sshMng.is_sudoer(username):
            # uklid: nemá být NOPASSWD, když není sudoer
            return _remove()

        try:
            content = f"{username} ALL=(ALL) NOPASSWD: ALL\n"
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)

            subprocess.run(["chown", "root:root", path], check=True)
            subprocess.run(["chmod", "0440", path], check=True)

            # validace přes visudo
            subprocess.run(["visudo", "-cf", path], check=True)
            return None
        except subprocess.CalledProcessError as e:
            # když visudo failne, radši soubor smaž a vrať chybu
            try:
                if os.path.exists(path):
                    os.remove(path)
            except:
                pass
            return f"{TXT_ERROR_OCCURRED}: {e}"
        except Exception as e:
            return f"{TXT_ERROR_OCCURRED}: {e}"

    # ---------- SSH password login policy ----------
    @staticmethod
    def _sshd_user_path(username: str) -> str:
        """Cesta k sshd_config.d souboru pro per-user SSH policy.
        Args:
            username (str): uživatelské jméno
        Returns:
            str: cesta k souboru
        """
        return os.path.join(sshMng.SSHD_D_DIR, f"{sshMng.SSHD_USER_PREFIX}{username}.conf")

    @staticmethod
    def is_password_login_disabled(username: str) -> bool:
        """True, pokud má uživatel per-user SSH policy zakazující PasswordAuthentication.
        Args:
            username (str): uživatelské jméno
        Returns:
            bool: True pokud má per-user SSH policy, jinak False
        """
        return os.path.isfile(sshMng._sshd_user_path(username))

    @staticmethod
    def _reload_sshd() -> str|None:
        """Reload SSH server služby (ssh / sshd)."""
        try:
            subprocess.run(
                ["systemctl", "reload", "ssh"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            return None
        except subprocess.CalledProcessError:
            try:
                subprocess.run(
                    ["systemctl", "reload", "sshd"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )
                return None
            except subprocess.CalledProcessError as e:
                return f"{TXT_ERROR_OCCURRED}: {e}"

    @staticmethod
    def set_password_login(username: str, enable: bool, require_totp: bool=True) -> str|None:
        """
        Per-user policy přes sshd_config.d.
        
        Args:
            username (str): uživatelské jméno
            enable (bool): True pro povolení PasswordAuthentication (odstraní per-user soubor), 
                           False pro zakázání PasswordAuthentication
            require_totp (bool): pokud True, vynutí publickey + keyboard-interactive
        Returns:
            str|None: chyba, pokud došlo k chybě, jinak None
        """
        path = sshMng._sshd_user_path(username)

        if enable:
            # smazat per-user override
            try:
                if os.path.exists(path):
                    os.remove(path)
                
                # reload sshd
                err = sshMng._reload_sshd()
                if err:
                    return err
                
                return None
            except Exception as e:
                return f"{TXT_ERROR_OCCURRED}: {e}"

        # enable == False
        # bezpečnost: bez klíčů tohle nedovol (aspoň autorizované klíče existují a nejsou prázdné)
        u = sshUser(username)
        if u.enabledKeysCount == 0:
            return TXT_SSH_MNG_024.format(name=username)  # nebo vlastní text: "authorized_keys empty"

        try:
            os.makedirs(sshMng.SSHD_D_DIR, exist_ok=True)

            if require_totp:
                methods = "publickey,keyboard-interactive"
                kbd = "yes"
            else:
                methods = "publickey"
                kbd = "no"

            conf = (
                f"Match User {username}\n"
                f"    PasswordAuthentication no\n"
                f"    PubkeyAuthentication yes\n"
                f"    KbdInteractiveAuthentication {kbd}\n"
                f"    AuthenticationMethods {methods}\n"
            )

            with open(path, "w", encoding="utf-8") as f:
                f.write(conf)

            subprocess.run(["chown", "root:root", path], check=True)
            subprocess.run(["chmod", "0644", path], check=True)

            # validace sshd konfigurace
            subprocess.run(["sshd", "-t"], check=True)

            # reload sshd
            err = sshMng._reload_sshd()
            if err:
                return err
            return None
        except subprocess.CalledProcessError as e:
            # revert soubor při failu
            try:
                if os.path.exists(path):
                    os.remove(path)
            except:
                pass
            return f"{TXT_ERROR_OCCURRED}: {e}"
        except Exception as e:
            return f"{TXT_ERROR_OCCURRED}: {e}"        

class listKeyRow:
    userName:str=""
    """Systémový uživatel"""
    fileName:str=""
    """jen jméno souboru bez přípony"""
    included:bool=False
    haveCert:bool=False
    
    def __init__(self, fileName:str, userName:str):
        self.fileName=fileName
        self.userName=userName
        self.check()
        
    def __repr__(self):
        return f"{self.fileName} {'inSSH' if self.included else ''} {'+cert' if self.haveCert else ''}"
    
    def showKey(self)->Union[str, None]:
        """zobrazí obsah klíče - public key
        
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        return sshMng.showKey(self.userName,self.fileName)
    
    def showCert(self)->Union[str, None]:
        """zobrazí obsah certifikátu - private key pro připojujícího se klienta
        """
        return sshMng.showCert(self.userName,self.fileName)
    
    def check(self):
        """aktualizuje properties podle aktuálního stavu
        """
        self.included=False
        self.haveCert=False
        if not sshMng.getFilePath_auth(self.userName):
            return
        self.included=sshMng.checkKeyIncluded(self.userName,self.fileName)
        self.haveCert=sshMng.certExists(self.userName,self.fileName)
    
    def addKey(self)->Union[str, None]:
        """přidá klíč do authorized_keys
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        return sshMng.addKey(self.userName,self.fileName)
    
    def remKey(self)->Union[str, None]:
        """smaže klíč z authorized_keys
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        return sshMng.delKey(self.userName,self.fileName)        
        
    def delMe(self)->Union[str, None]:
        """smaže klíč a certifikát
        Returns:
            str: chyba, pokud došlo k chybě
            None: pokud OK
        """
        if (e:=sshMng.deleCert(self.userName,self.fileName)):
            return e
        return None
        
class sshUser:
    _userName:str=""
    _keys:List[listKeyRow]=None
    
    @property
    def userName(self)->str:
        """Jméno systémového uživatele"""
        return self._userName
        
    @property
    def keys(self)->List[listKeyRow]:
        """Seznam klíčů pro uživatele"""
        return self._keys
        
    @property
    def keyCount(self)->int:
        """Počet klíčů pro uživatele"""
        return len(self.keys) if self.keys else 0
    
    @property
    def enabledKeys(self)->List[listKeyRow]:
        """Seznam povolených klíčů pro uživatele (přítomné v authorized_keys)"""
        if not self.keys:
            return []
        return [k for k in self.keys if k.included]
    
    @property
    def enabledKeysCount(self)->int:
        """Počet povolených klíčů pro uživatele (přítomné v authorized_keys)"""
        return len(self.enabledKeys)
    
    @property
    def hasSudo(self)->bool:
        """True pokud uživatel má sudo práva"""
        return sshMng.is_sudoer(self.userName)
    
    def __init__(self,userName:str):
        self._userName=userName
        self.refresh()
        
    def refresh(self):
        if not userExists(self._userName):
            raise ValueError(f"User {self._userName} does not exist.")
        self._keys=sshMng.getKeyList(self._userName)
        if not self._keys:
            self._keys=[]
            
    def __repr__(self):
        return f"{self.userName} (keys: {self.keyCount})" + (" sudo" if self.hasSudo else "")
            
    def createCerKey(self)->Union[str, None]:
        """Vytvoří certifikát pro uživatele"""
        return sshMng.createCert(self.userName)
    
    @property
    def isSudoer(self) -> bool:
        """True pokud uživatel patří do sudo skupiny"""
        return sshMng.is_sudoer(self.userName)

    @property
    def hasSudoNoPasswd(self) -> bool:
        """True pokud má uživatel NOPASSWD pravidlo v sudoers.d"""
        return sshMng.has_sudo_nopasswd(self.userName)

    @property
    def passwordLoginDisabled(self) -> bool:
        """True pokud má uživatel zakázané přihlašování heslem přes per-user sshd_config.d"""
        return sshMng.is_password_login_disabled(self.userName)
    
    def enforceSudoNoPasswd(self, enable: bool) -> str|None:
        """Nastaví nebo odstraní NOPASSWD pravidlo v sudoers.d pro uživatele.
        
        Args:
            enable (bool): True pro vytvoření NOPASSWD pravidla, False pro odstranění
            
        Returns:
            str|None: chyba, pokud došlo k chybě, jinak None
        """
        return sshMng.enforce_sudo_nopasswd(self.userName, enable)
    
    def setPasswordLogin(self, enable: bool, require_totp: bool=True) -> str|None:
        """Nastaví per-user sshd_config.d pro povolení nebo zakázání přihlašování heslem.
        
        Args:
            enable (bool): True pro povolení PasswordAuthentication, False pro zakázání
            require_totp (bool): pokud True, vynutí publickey + keyboard-interactive
        Returns:
            str|None: chyba, pokud došlo k chybě, jinak None
        """
        return sshMng.set_password_login(self.userName, enable, require_totp)
        
class sshUsers:
    _users:List[sshUser]=None
    
    @property
    def users(self)->Union[sshUser, None]:
        """Seznam uživatelů"""
        return self._users
        
    def __init__(self):
        self.refresh()
          
    def refresh(self):
        """Aktualizuje seznam uživatelů"""
        self._users=[]
        # /home may contain legacy or application directories without a UNIX account.
        # List only real system users, leaving orphaned directories untouched.
        for u in getUserList(userExists):
            self._users.append(sshUser(u))
            
    def getUser(self,userName:str)->Union[sshUser, None]:
        """Vrátí uživatele podle jména
        
        Parameters:
            userName (str): jméno uživatele
            
        Returns:
            sshUser: uživatel
            None: pokud uživatel neexistuje
        """
        for u in self._users:
            if u.userName==userName:
                return u
        return None
    
    def createUser(self)->Union[str, None]:
        """Vytvoří nového uživatele"""
        return sshMng.createSysUser()
    
    def __iter__(self):
        return iter(self._users)

    def __len__(self):
        return len(self._users)
    
    def __repr__(self):
        return f"{len(self)} users"
    
    def __getitem__(self, key):
        return self._users[key]