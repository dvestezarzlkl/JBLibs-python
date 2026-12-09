from libs.JBLibs.helper import getLogger
log = getLogger("sambaPoint")

import os,re,pwd,time,grp,subprocess,socket,secrets
import shutil,tempfile
from ..systemdService import c_service
from .mountPoint import sftpUserMountpoint
import threading
from .ssh import restart_sshd

SMB_CFG_DIR:str = "/etc/samba"

SMB_SFT_USER:str = "sftp_samba_user"
"""Uživatelské jméno pro přístup k Samba SFTP mount pointům."""
SMB_CRED_FILE:str = "/etc/samba/.smb_sftp_creds"

__INIT_DONE__=False
"""Indikátor, zda byla inicializace provedena."""

__INIT_LOCK__=threading.Lock()
"""Zámek pro inicializaci."""

class ManagedCIFSTargetNotEmptyError(RuntimeError):
    """Managed CIFS target contains unexpected local data while unmounted."""
    def __init__(self, target:str):
        self.target = target
        super().__init__(
            f"Managed CIFS target {target} is not empty while unmounted; "
            "refusing to hide underlying data beneath the mount."
        )


class ManagedCIFSInvariantError(RuntimeError):
    """Final managed CIFS configuration does not match the live mount table."""
    def __init__(
        self,
        *,
        missing:list[tuple[str, str]]|None=None,
        unexpected:list[tuple[str, str]]|None=None,
    ):
        self.missing = tuple(missing or ())
        self.unexpected = tuple(unexpected or ())
        parts = []
        if self.missing:
            parts.append(
                "missing=" + ", ".join(f"{source}->{target}" for source, target in self.missing)
            )
        if self.unexpected:
            parts.append(
                "unexpected=" + ", ".join(f"{source}->{target}" for source, target in self.unexpected)
            )
        super().__init__(
            "Managed CIFS invariant failed"
            + (": " + "; ".join(parts) if parts else ".")
        )


class smbHelp:    
    toMount:list[str] = []
    requireSambaRestart:bool = False
    toRemove:list[str] = []
    """Fullpath seznam mount pointů, které je potřeba odebrat při odebrání mountpointů"""
    toCloseShares:set[str] = set()
    """Managed Samba shares whose established service connections must be closed after config reload."""
    _batchDepth:int = 0
    """Hloubka vnořené dávky změn; post-processing proběhne až při návratu na nulu."""
    lastError:Exception|None = None
    """Poslední konkrétní chyba nejvyšší Samba/CIFS batch transakce."""
    lastRecoveryError:Exception|None = None
    """Sekundární chyba při best-effort obnově dostupnosti po neúspěšné transakci."""
    CIFS_BOOT_DEPENDENCY:str = "x-systemd.requires=smbd.service"
    CIFS_MOUNT_RETRY_COUNT:int = 20
    """Počet opakování transientního CIFS ENOENT po reloadu Samba."""
    CIFS_MOUNT_RETRY_DELAY:float = 0.25
    """Prodleva mezi opakovanými mount pokusy po reloadu Samba."""

    @staticmethod
    def loadSambaCredFile()->str|None:
        """Načte existující app-owned CIFS credential; chybějící soubor vrací None."""
        if not os.path.exists(SMB_CRED_FILE):
            return None
        if not os.path.isfile(SMB_CRED_FILE):
            raise RuntimeError(f"Samba credential path is not a regular file: {SMB_CRED_FILE}")

        try:
            values = {}
            with open(SMB_CRED_FILE, "r") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if not line or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    values[key.strip()] = value
            if values.get("username") != SMB_SFT_USER:
                raise RuntimeError(
                    f"Samba credential file {SMB_CRED_FILE} has an unexpected username."
                )
            password = values.get("password")
            if not password:
                raise RuntimeError(
                    f"Samba credential file {SMB_CRED_FILE} has no password."
                )
            os.chown(SMB_CRED_FILE, 0, 0)
            os.chmod(SMB_CRED_FILE, 0o600)
            return password
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"Failed to read Samba credential file {SMB_CRED_FILE}: {e}") from e

    @staticmethod
    def createSambaCredFile(password:str)->None:
        """Atomicky vytvoří nový root-only credentials soubor; existující nikdy nepřepisuje."""
        cred_dir = os.path.dirname(SMB_CRED_FILE)
        if not os.path.isdir(cred_dir):
            os.makedirs(cred_dir, exist_ok=True)
            os.chown(cred_dir, 0, 0)
            os.chmod(cred_dir, 0o700)

        content = f"username={SMB_SFT_USER}\npassword={password}\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(SMB_CRED_FILE, flags, 0o600)
            try:
                os.write(fd, content.encode())
            finally:
                os.close(fd)
            os.chown(SMB_CRED_FILE, 0, 0)
            os.chmod(SMB_CRED_FILE, 0o600)
        except FileExistsError:
            raise RuntimeError(
                f"Samba credential file {SMB_CRED_FILE} appeared during initialization; retry."
            )
        except Exception as e:
            raise RuntimeError(f"Failed to create Samba credential file {SMB_CRED_FILE}: {e}") from e

    @staticmethod
    def ensureSambaCredFile()->tuple[str, bool]:
        """Vrátí (password, created); nový secret generuje pouze při čisté instalaci."""
        password = smbHelp.loadSambaCredFile()
        if password is not None:
            return password, False

        password = secrets.token_urlsafe(32)
        smbHelp.createSambaCredFile(password)
        return password, True

    @staticmethod
    def checkSambaInstalled() -> bool:
        """Zkontroluje, zda je Samba nainstalována v systému.
        
        Returns:
            bool: True pokud je Samba nainstalována, jinak False.
        """
        from shutil import which
        return which("smbd") is not None
    
    @staticmethod
    def checkCIFSInstalled() -> bool:
        """Zkontroluje, zda je CIFS nainstalován v systému.
        
        Returns:
            bool: True pokud je CIFS nainstalován, jinak False.
        """
        from shutil import which
        return which("mount.cifs") is not None
        
    @staticmethod
    def sambaPassdbUserExists()->bool:
        """Vrátí True, pokud je servisní uživatel už zapsaný v Samba passdb."""
        try:
            proc = subprocess.run(
                ["pdbedit", "-L", "-u", SMB_SFT_USER],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return proc.returncode == 0
        except OSError as e:
            raise RuntimeError(f"Failed to query Samba passdb user {SMB_SFT_USER}: {e}") from e

    @staticmethod
    def ensureSambaUserPwd(password:str)->None:
        """Vytvoří/nastaví Samba passdb heslo z již uloženého app-owned credentialu."""
        try:
            log.info(f"Setting password for Samba SFTP user {SMB_SFT_USER}.")
            subprocess.run([
                "smbpasswd",
                "-s",
                "-a",
                SMB_SFT_USER
            ], input=f"{password}\n{password}\n".encode(), check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Failed to set password for Samba SFTP user {SMB_SFT_USER}: {e}") from e

    @staticmethod
    def ensureSambaUserExists(password:str)->None:
        """Zajistí UNIX i Samba passdb účet bez resetu hesla při běžném startu."""
        try:
            pwd.getpwnam(SMB_SFT_USER)
            unix_exists = True
            log.info(f"Samba SFTP UNIX user {SMB_SFT_USER} already exists.")
        except KeyError:
            unix_exists = False
            log.info(f"Samba SFTP UNIX user {SMB_SFT_USER} does not exist. Creating it.")

        if not unix_exists:
            try:
                subprocess.run([
                    "useradd",
                    "-M",
                    "-s", "/sbin/nologin",
                    SMB_SFT_USER
                ], check=True)
            except subprocess.CalledProcessError as e:
                raise RuntimeError(f"Failed to create Samba SFTP user {SMB_SFT_USER}: {e}") from e

        if smbHelp.sambaPassdbUserExists():
            log.info(f"Samba passdb user {SMB_SFT_USER} already exists; keeping its password.")
            return

        smbHelp.ensureSambaUserPwd(password)
        log.info(f"Samba SFTP user {SMB_SFT_USER} initialized successfully.")

    def write_or_replace_samba_section(section: str, content: str):
        """
        Přidá nebo přepíše celou share sekci v smb.conf.
        Args:
            section: název sekce bez []
            content: kompletní obsah sekce (může být více řádků)
        """

        section_header = f"[{section}]"
        if content.strip():
            new_section_block = section_header + "\n" + content.rstrip() + "\n"
        else:
            new_section_block = ""

        conf_file = os.path.join(SMB_CFG_DIR, "smb.conf")
        if not os.path.isfile(conf_file):
            raise RuntimeError(f"Samba configuration file does not exist: {conf_file}")
        
        with open(conf_file, "r") as f:
            lines = f.readlines()

        out = []
        inside = False
        replaced = False

        for line in lines:
            stripped = line.strip()

            if stripped.lower().startswith("[") and stripped.endswith("]"):
                current_section = stripped[1:-1]

                if inside:
                    # ukončení staré sekce – vložíme novou
                    out.append(new_section_block)
                    inside = False
                    replaced = True

                if current_section.lower() == section.lower():
                    inside = True
                    continue  # přeskočit starou sekci

            if not inside:
                out.append(line)

        # pokud sekce nebyla nalezena – přidáme na konec
        if not replaced:
            if not out[-1].endswith("\n"):
                out.append("\n")
            out.append(new_section_block)

        with open(conf_file, "w") as f:
            f.writelines(out)


    @staticmethod    
    def ensureSambaSharePoint(
        target:str,
        for_user:str,
        share_base_name:str,
        forceUser:str,
        forceGrp:str,
        rw:bool=True,
        my:bool=False
    )->None:
        """Přidá nový mount point do Samba konfigurace.
        Args:
            target (str): cesta k adresáři, který se má namountovat
            for_user (str): uživatel, pro kterého je share určen pod tímto jménem se dělá sharepoint
                    ne pod jménem forceUser
            share_base_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            forceUser (str): uživatel, pod kterým bude mount point přístupný
            forceGrp (str): skupina, pod kterou bude mount point přístupný
            rw (bool): pokud True, mount point bude read-write, jinak readonly
            my (bool): pokud True, mount point bude vlastněn uživatelem `forceUser`, jinak root
        Raises:
            RuntimeError: pokud dojde k chybě při přidávání mount pointu
        """
        initEnsureSamba()
        
        # test fyz cesty, musí existovat
        if not os.path.isdir(target):
            raise RuntimeError(f"Samba mount target path does not exist or is not a directory: {target}")
        
        # test práv uživatele a skupiny
        try:
            pw = pwd.getpwnam(forceUser)
        except Exception as e:
            raise RuntimeError(f"Samba mount point force user does not exist: {forceUser}")
        try:
            import grp
            gr = grp.getgrnam(forceGrp)
        except Exception as e:
            raise RuntimeError(f"Samba mount point force group does not exist: {forceGrp}")
        
        # má adresář právo pro uživatele a skupinu?
        st=os.stat(target)
        if st.st_uid != pw.pw_uid:
            raise RuntimeError(f"Samba mount target path {target} is not owned by user {forceUser}.")
        if st.st_gid != gr.gr_gid:
            raise RuntimeError(f"Samba mount target path {target} is not owned by group {forceGrp}.")
            
        share_name=makeShareNameSafe(share_base_name,for_user, True)
                
        log.info(f"Adding Samba mount point config to section [{share_name}]:")
        log.info(f" - target: {target}")
        log.info(f" - force user: {forceUser}")
        log.info(f" - force group: {forceGrp}")

        ro="no"
        if not rw:
            log.info(" - mountpoint will be read-only")
            ro="yes"        
        
        if my:
            log.info(" - mountpoint will be owned by the force user")
            # forceUser=for_user
        
        share_cfg=f"""
    path = {target}
    valid users = {SMB_SFT_USER}
    force user = {forceUser}
    force group = {forceGrp}
    browsable = yes
    writable = yes
    read only = {ro}
    create mask = 0770
    directory mask = 0770
    """
        smbHelp.write_or_replace_samba_section(share_name, share_cfg)
        
    @staticmethod
    def removeSambaSharePoint(share_base_name:str, for_user:str)->None:
        """Odebere mount point ze Samba konfigurace.
        Args:
            share_base_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            for_user (str): uživatel, pro kterého je share určen
        Raises:
            RuntimeError: pokud dojde k chybě při odebírání mount pointu
        """        
        share_name=makeShareNameSafe(share_base_name,for_user, True)     
        log.info(f"Removing Samba mount point config for section [{share_name}].")
        smbHelp.write_or_replace_samba_section(share_name, "")  # přepíšeme prázdným obsahem – smaže se
            
    @staticmethod
    def getSambaShareReadOnly(share_base_name:str, for_user:str)->bool|None:
        """Return the managed Samba share read-only state from smb.conf.

        The SFTP mount manifest historically stores only alias and real path, so
        the effective Samba share is the authoritative source for RO/RW
        reconciliation during Apply. ``None`` means the section or setting could
        not be determined and callers should repair/recreate the managed point.
        """
        share_name = makeShareNameSafe(share_base_name, for_user, True)
        conf_file = os.path.join(SMB_CFG_DIR, "smb.conf")
        if not os.path.isfile(conf_file):
            return None

        in_section = False
        try:
            with open(conf_file, "r") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped or stripped.startswith(("#", ";")):
                        continue
                    if stripped.startswith("[") and stripped.endswith("]"):
                        current = stripped[1:-1].strip()
                        if in_section:
                            break
                        in_section = current.lower() == share_name.lower()
                        continue
                    if not in_section or "=" not in stripped:
                        continue
                    key, value = stripped.split("=", 1)
                    if key.strip().lower() != "read only":
                        continue
                    normalized = value.split("#", 1)[0].split(";", 1)[0].strip().lower()
                    if normalized in ("yes", "true", "1"):
                        return True
                    if normalized in ("no", "false", "0"):
                        return False
                    return None
        except Exception as e:
            log.warning(f"Failed to read Samba access mode for share {share_name}: {e}")
            return None
        return None

    @staticmethod
    def reloadSystemdDaemon()->bool:
        """Reload systemd po změně /etc/fstab.
        Volání je synchronní; další pevná čekací doba není potřeba.
        Returns:
            bool: True pokud reload proběhl úspěšně, jinak False.
        """
        log.info("Reloading systemd daemon.")
        try:
            subprocess.run(
                ["systemctl", "daemon-reload"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True
            )
            log.info("Systemd daemon reloaded successfully.")
            return True
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode().strip() if e.stderr else str(e)
            log.error(f"Failed to reload systemd daemon: {stderr}")
            log.exception(e)
            return False
            
    @staticmethod
    def ensureFstabCIFScfg(for_user:str, base_share_name: str, forceUser: str, forceGroup: str, target: str) -> bool:
        """
        Zajistí, že je v /etc/fstab správná a jediná konfigurace pro CIFS mount.
        Nejprve odstraní staré verze podle komentáře, potom přidá nový řádek.
        """

        # nejdřív odstraníme starý zápis
        smbHelp.removeFstabCIFScfg(base_share_name, for_user)

        fstab_file = "/etc/fstab"
        cifs_line = smbHelp.getCIFSLine(for_user, base_share_name, target, forceUser, forceGroup)

        try:
            # načti existující obsah
            existing = []
            if os.path.isfile(fstab_file):
                with open(fstab_file, "r") as f:
                    existing = f.readlines()

            # pokud poslední řádek nekončí newline → přidej
            need_newline = existing and not existing[-1].endswith("\n")

            with open(fstab_file, "a") as f:
                if need_newline:
                    f.write("\n")
                f.write(cifs_line + "\n")

            log.info(
                f"Added CIFS mount line to {fstab_file} "
                f"for share '{base_share_name}' (user={for_user})."
            )
            return True

        except Exception as e:
            log.error(f"Failed to ensure CIFS mount line in {fstab_file}: {e}")
            log.exception(e)
            return False

        
    @staticmethod    
    def removeFstabCIFScfg(base_share_name: str, for_user: str) -> bool:
        """
        Odebere konfiguraci pro připojení Samba share z /etc/fstab.
        Hledá přesný komentář generovaný getCifsCommnet().
        
        Returns:
            bool: True pokud byl řádek odstraněn nebo neexistoval.
        """

        fstab_file = "/etc/fstab"
        comment = smbHelp.getCifsCommnet(base_share_name, for_user).strip()

        if not os.path.isfile(fstab_file):
            log.info(f"{fstab_file} does not exist. Nothing to remove.")
            return True

        try:
            with open(fstab_file, "r") as f:
                lines = f.readlines()

            new_lines = []
            removed = False

            for line in lines:
                if comment in line:
                    log.info(f"Removing CIFS fstab entry for {base_share_name} ({for_user}).")
                    removed = True
                    continue
                new_lines.append(line)

            if removed:
                # odstraň prázdné řádky na konci
                while new_lines and not new_lines[-1].strip():
                    new_lines.pop()

                with open(fstab_file, "w") as f:
                    f.writelines(new_lines)

            return True

        except Exception as e:
            log.error(f"Failed to remove CIFS line in {fstab_file}: {e}")
            log.exception(e)
            return False


    @staticmethod
    def getCIFSpath(base_share_name:str, forUser:str, host:str="127.0.0.1")->str:
        """Získá cestu k Samba share config souboru pro zadaný mount point.        
        Args:
            base_share_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            forUser (str): uživatel, pro kterého je share určen
            host (str): hostname nebo IP adresa serveru Samba, defaultně je localhost
        Returns:
            str: cesta pro cifs share config soubor např
                `//127.0.0.1/sftp_mount_user_sharename`
        """
        share_name=makeShareNameSafe(base_share_name, forUser, True)        
        return f"//{host}/{share_name}"
        
    def getCifsCommnet(base_share_name:str, forUser:str)->str:
        """Získá komentář pro CIFS mount point.
        Args:
            base_share_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            forUser (str): uživatel, pro kterého je share určen
        Returns:
            str: komentář pro CIFS mount point
        """
        share_name=makeShareNameSafe(base_share_name, forUser, True)        
        return f"# Samba SFTP mount {share_name} do not modify or remove"
        
    @staticmethod
    def getCIFSLine(for_user:str, base_share_name:str, target:str, forceUser:str, forceGroup:str, host:str="127.0.0.1")->str:
        """Získá řádek pro připojení Samba share do fstab.
        Args:
            for_user (str): uživatel, pro kterého je share určen
            base_share_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            target (str): cesta, kam se má share namountovat (sftp mountpoint)
            forceUser (str): uživatel, pro kterého je share určen
            forceGroup (str): skupina, pro kterou je share určen
            host (str): hostname nebo IP adresa serveru Samba, defaultně je localhost
        Returns:
            str: řádek pro fstab
        """
        cifs_path=smbHelp.getCIFSpath(base_share_name, for_user, host)
        # získáme uid a gid pro forUser
        try:
            pw = pwd.getpwnam(forceUser)
        except Exception as e:
            raise RuntimeError(f"Samba mount point force user does not exist: {forceUser}")
        try:
            gr = grp.getgrnam(forceGroup)
        except Exception as e:
            raise RuntimeError(f"Samba mount point force group does not exist: {forceGroup}")
        try:
            uid=str(pw.pw_uid)
            gid=str(gr.gr_gid)
        except Exception as e:
            raise RuntimeError(f"Failed to get uid/gid for user/group {forceUser}: {e}")
        
        # options=f"credentials={SMB_CRED_FILE},uid={uid},gid={gid},rw,iocharset=utf8,file_mode=0770,dir_mode=0770"
        options=f"credentials={SMB_CRED_FILE},uid=0,gid=0,rw,iocharset=utf8,file_mode=0777,dir_mode=0777"
        if smbHelp._isManagedCIFSSource(cifs_path):
            options += "," + smbHelp.CIFS_BOOT_DEPENDENCY
        fstab_line=f"{cifs_path} {target} cifs {options} 0 0 " +smbHelp.getCifsCommnet(base_share_name, for_user)
        return fstab_line

    @staticmethod
    def isMounted(base_share_name:str, forUser:str)->bool:
        """Zkontroluje, zda je mount point namountován.
        Args:
            base_share_name (str): základní jméno share (bude doplněno o prefix "sftp_mount_" )
            forUser (str): uživatel, pro kterého je share určen
        Returns:
            bool: True pokud je mount point namountován
        Raises:
            RuntimeError: pokud dojde k chybě při kontrole mount pointu
        """
        cifs_path=smbHelp.getCIFSpath(base_share_name, forUser)
        try:
            with open("/proc/mounts","r") as f:
                for line in f:
                    if cifs_path in line:
                        return True  # je namountováno
            return False
        except Exception as e:
            msg=f"Failed to check if Samba SFTP mount point {cifs_path} is mounted: {e}"
            log.error(msg)
            log.exception(e)
            raise RuntimeError(msg)

    @staticmethod
    def beginBatch()->None:
        """Zahájí (případně vnoří) dávku Samba/CIFS změn."""
        if smbHelp._batchDepth == 0:
            smbHelp.lastError = None
        smbHelp._batchDepth += 1
        log.debug(f"Samba/CIFS change batch depth increased to {smbHelp._batchDepth}.")

    @staticmethod
    def endBatch()->bool:
        """Ukončí dávku a na nejvyšší úrovni provede jediný post-processing."""
        if smbHelp._batchDepth <= 0:
            log.warning("Samba/CIFS endBatch called without a matching beginBatch.")
            return smbHelp.finalizeMountpointChanges()

        smbHelp._batchDepth -= 1
        log.debug(f"Samba/CIFS change batch depth decreased to {smbHelp._batchDepth}.")
        if smbHelp._batchDepth > 0:
            return True
        return smbHelp.finalizeMountpointChanges()

    @staticmethod
    def _isManagedCIFSSource(source:str)->bool:
        return (
            source.startswith("//127.0.0.1/sftp_mount_")
            or source.startswith("//localhost/sftp_mount_")
        )

    @staticmethod
    def _managedCIFSShareName(source:str)->str|None:
        """Vrátí jméno spravovaného share ze zdrojové CIFS cesty."""
        if not smbHelp._isManagedCIFSSource(source):
            return None
        return source.rstrip("/").rsplit("/", 1)[-1]

    @staticmethod
    def _withCIFSBootDependency(line:str)->str:
        """Migrate only app-owned loopback CIFS fstab records, preserving all other bytes."""
        match = re.match(
            r"^[ \t]*(\S+)[ \t]+\S+[ \t]+cifs[ \t]+(\S+)"
            r"[ \t]+\d+[ \t]+\d+[ \t]+(#.*?)[ \t]*(?:\r?\n)?$",
            line
        )
        if not match:
            return line
        source, options, comment = match.groups()
        share_name = smbHelp._managedCIFSShareName(source)
        if not share_name or comment != f"# Samba SFTP mount {share_name} do not modify or remove":
            return line
        dependency = smbHelp.CIFS_BOOT_DEPENDENCY
        if dependency in options.split(","):
            return line
        start, end = match.span(2)
        return line[:start] + options + "," + dependency + line[end:]

    @staticmethod
    def migrateManagedCIFSBootDependencies(fstab_file:str="/etc/fstab")->bool:
        """Persist boot ordering for legacy managed records; never unmount or reload Samba."""
        path = os.path.realpath(fstab_file)
        try:
            with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as src:
                original_stat = os.fstat(src.fileno())
                original = src.readlines()
        except FileNotFoundError:
            return False

        migrated = [smbHelp._withCIFSBootDependency(line) for line in original]
        if migrated == original:
            return False

        # Stage a complete replacement on the same filesystem. Retain the original
        # owner, permissions and filesystem metadata (including ACLs where supported).
        staged_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", errors="surrogateescape", newline="",
                prefix=".fstab.sftp-", dir=os.path.dirname(path), delete=False
            ) as staged:
                staged_path = staged.name
                staged_stat = os.fstat(staged.fileno())
                if (staged_stat.st_uid, staged_stat.st_gid) != (original_stat.st_uid, original_stat.st_gid):
                    os.fchown(staged.fileno(), original_stat.st_uid, original_stat.st_gid)
                shutil.copystat(path, staged_path)
                staged.writelines(migrated)
                staged.flush()
                os.fsync(staged.fileno())

            current = os.stat(path)
            if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
                original_stat.st_dev, original_stat.st_ino, original_stat.st_size,
                original_stat.st_mtime_ns, original_stat.st_ctime_ns
            ):
                raise RuntimeError("fstab changed concurrently; refusing to overwrite it.")
            os.replace(staged_path, path)
        finally:
            if staged_path and os.path.exists(staged_path):
                os.unlink(staged_path)

        log.info("Added smbd.service boot dependencies to managed SambaVault CIFS fstab entries.")
        return True

    @staticmethod
    def getMountedManagedCIFS()->list[tuple[str, str]]:
        """Vrátí (source, target) všech aktivních spravovaných loopback CIFS mountů."""
        mounts:list[tuple[str, str]] = []
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) < 3:
                        continue
                    source, target, fs_type = parts[:3]
                    if fs_type == "cifs" and smbHelp._isManagedCIFSSource(source):
                        mounts.append((source, target))
        except Exception as e:
            raise RuntimeError(f"Failed to list mounted managed CIFS mountpoints: {e}") from e
        return mounts

    @staticmethod
    def getConfiguredManagedCIFS()->list[tuple[str, str]]:
        """Vrátí (source, target) spravovaných CIFS položek z aktuálního /etc/fstab."""
        mounts:list[tuple[str, str]] = []
        fstab_file = "/etc/fstab"
        try:
            if not os.path.isfile(fstab_file):
                return mounts
            with open(fstab_file, "r") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    parts = stripped.split()
                    if len(parts) < 3:
                        continue
                    source, target, fs_type = parts[:3]
                    if fs_type == "cifs" and smbHelp._isManagedCIFSSource(source):
                        item = (source, target)
                        if item not in mounts:
                            mounts.append(item)
        except Exception as e:
            raise RuntimeError(f"Failed to read managed CIFS mountpoints from {fstab_file}: {e}") from e
        return mounts

    @staticmethod
    def getManagedCIFSInvariant(
        configured_mounts:list[tuple[str, str]]|None=None,
        mounted_mounts:list[tuple[str, str]]|None=None,
    )->tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """Return (missing, unexpected) for the complete managed CIFS set.

        The exact (source, target) pairs from app-owned /etc/fstab entries are
        authoritative. A target mounted from another managed source is therefore
        both missing (expected pair) and unexpected (actual pair); it is never
        silently over-mounted.
        """
        configured = (
            smbHelp.getConfiguredManagedCIFS()
            if configured_mounts is None
            else list(configured_mounts)
        )
        mounted = (
            smbHelp.getMountedManagedCIFS()
            if mounted_mounts is None
            else list(mounted_mounts)
        )
        configured_set = set(configured)
        mounted_set = set(mounted)
        return (
            sorted(configured_set - mounted_set, key=lambda item: item[1]),
            sorted(mounted_set - configured_set, key=lambda item: item[1]),
        )

    @staticmethod
    def assertManagedCIFSInvariant()->int:
        """Require every configured managed CIFS pair to be live, with no stale extras."""
        configured = smbHelp.getConfiguredManagedCIFS()
        mounted = smbHelp.getMountedManagedCIFS()
        missing, unexpected = smbHelp.getManagedCIFSInvariant(configured, mounted)
        if missing or unexpected:
            raise ManagedCIFSInvariantError(
                missing=missing,
                unexpected=unexpected,
            )
        log.info(
            f"Managed CIFS invariant verified: {len(configured)} configured / "
            f"{len(mounted)} mounted."
        )
        return len(configured)

    @staticmethod
    def waitManagedCIFSInvariant(
        timeout:float=5.0,
        interval:float=0.25,
    )->bool:
        """Poll the complete invariant so normal boot/systemd mounts may settle first."""
        deadline = time.time() + max(0.0, timeout)
        while True:
            missing, unexpected = smbHelp.getManagedCIFSInvariant()
            if not missing and not unexpected:
                return True
            if unexpected:
                # A stale/wrong live managed mount is not a readiness race.
                return False
            if time.time() >= deadline:
                return False
            time.sleep(interval)

    @staticmethod
    def reconcileAllManagedCIFS(
        *,
        allow_samba_restart:bool=True,
        settle_timeout:float=0.0,
    )->int:
        """Restore and verify the complete app-owned managed CIFS set.

        This is the common availability contract for interactive Apply and the
        post-boot oneshot. It never mounts over non-empty underlying targets and
        never silently unmounts an unexpected live managed mount.
        """
        configured = smbHelp.getConfiguredManagedCIFS()
        missing, unexpected = smbHelp.getManagedCIFSInvariant(
            configured,
            smbHelp.getMountedManagedCIFS(),
        )
        if not missing and not unexpected:
            return len(configured)
        if unexpected:
            raise ManagedCIFSInvariantError(
                missing=missing,
                unexpected=unexpected,
            )

        if settle_timeout > 0 and smbHelp.waitManagedCIFSInvariant(
            timeout=settle_timeout,
            interval=0.25,
        ):
            return smbHelp.assertManagedCIFSInvariant()

        if not validateSambaConfig():
            raise RuntimeError(
                "Cannot reconcile managed CIFS mounts: Samba configuration is invalid."
            )
        if not smbHelp.waitSambaAlive(10.0, 0.2):
            if not allow_samba_restart or not restartSambaService():
                raise RuntimeError(
                    "Cannot reconcile managed CIFS mounts: Samba is not ready."
                )

        restart_used = False
        last_error:Exception|None = None
        for _ in range(2):
            configured = smbHelp.getConfiguredManagedCIFS()
            mounted = smbHelp.getMountedManagedCIFS()
            missing, unexpected = smbHelp.getManagedCIFSInvariant(
                configured,
                mounted,
            )
            if not missing and not unexpected:
                return len(configured)
            if unexpected:
                raise ManagedCIFSInvariantError(
                    missing=missing,
                    unexpected=unexpected,
                )

            missing_targets = {target for _, target in missing}
            smbHelp.prepareConfiguredMountpointDirectories(missing_targets)
            try:
                smbHelp.mountConfiguredManagedCIFS(missing)
                return smbHelp.assertManagedCIFSInvariant()
            except Exception as exc:
                last_error = exc
                if restart_used or not allow_samba_restart:
                    raise
                log.warning(
                    "Global managed CIFS reconcile failed; performing one full "
                    f"smbd restart before the final retry: {exc}"
                )
                if not restartSambaService():
                    raise RuntimeError(
                        f"Managed CIFS reconcile failed and smbd restart failed: {exc}"
                    ) from exc
                restart_used = True

        if last_error is not None:
            raise last_error
        return smbHelp.assertManagedCIFSInvariant()

    @staticmethod
    def getBatchAffectedCIFSTargets(
        mounted_mounts:list[tuple[str, str]],
        configured_mounts:list[tuple[str, str]]
    )->set[str]:
        """Odvodí fyzické CIFS targety změněné v aktuální dávce.

        toRemove pokrývá odstranění a recreate. toMount pokrývá nové pointy.
        toCloseShares zachová identitu změněného share i při pre-delete záloze,
        která záměrně odebere target z toRemove.
        """
        affected_targets = set(smbHelp.toRemove)
        affected_shares = set(smbHelp.toCloseShares)
        for source in smbHelp.toMount:
            share_name = smbHelp._managedCIFSShareName(source)
            if share_name:
                affected_shares.add(share_name)

        for source, target in [*mounted_mounts, *configured_mounts]:
            share_name = smbHelp._managedCIFSShareName(source)
            if target in affected_targets or share_name in affected_shares:
                affected_targets.add(target)
        return affected_targets

    @staticmethod
    def unmountManagedCIFS(
        mounts:list[tuple[str, str]],
        targets:set[str]
    )->None:
        """Odmountuje pouze spravované CIFS targety změněné v aktuální dávce."""
        for source, target in reversed(mounts):
            if target not in targets:
                continue
            log.info(f"Unmounting managed CIFS mount {source} from {target} before Samba reload.")
            try:
                subprocess.run(
                    ["umount", target],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=True
                )
                if any(
                    live_target == target
                    for _, live_target in smbHelp.getMountedManagedCIFS()
                ):
                    raise RuntimeError(
                        f"umount returned success but managed CIFS target is still mounted: {target}"
                    )
            except subprocess.CalledProcessError as e:
                stderr = e.stderr.decode().strip() if e.stderr else str(e)
                raise RuntimeError(f"Failed to unmount managed CIFS mount {target}: {stderr}") from e

    @staticmethod
    def mountConfiguredManagedCIFS(mounts:list[tuple[str, str]])->None:
        """Připojí spravované CIFS položky po Samba reloadu.

        Samba může po úspěšném systemctl reload smbd krátce přijímat spojení,
        ale nový/změněný share ještě nemusí být viditelný všem workerům. V tom
        případě mount.cifs typicky vrátí ENOENT. Takový stav krátce opakujeme;
        ostatní chyby selžou okamžitě.
        """
        for source, target in mounts:
            log.info(f"Mounting configured CIFS mount {source} on {target}.")
            if not os.path.isdir(target):
                raise RuntimeError(f"Configured CIFS mount target does not exist: {target}")

            attempt = 0
            while True:
                try:
                    subprocess.run(
                        ["mount", target],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        check=True
                    )
                    if (source, target) not in set(smbHelp.getMountedManagedCIFS()):
                        raise RuntimeError(
                            "mount returned success but managed CIFS read-back is missing "
                            f"{source} on {target}"
                        )
                    break
                except subprocess.CalledProcessError as e:
                    stderr = e.stderr.decode(errors="replace").strip() if e.stderr else str(e)
                    transient_enoent = (
                        "mount error(2)" in stderr
                        or "No such file or directory" in stderr
                    )
                    if transient_enoent and attempt < smbHelp.CIFS_MOUNT_RETRY_COUNT:
                        attempt += 1
                        log.warning(
                            f"CIFS share {source} is not ready after Samba reload "
                            f"(attempt {attempt}/{smbHelp.CIFS_MOUNT_RETRY_COUNT}); "
                            f"retrying in {smbHelp.CIFS_MOUNT_RETRY_DELAY}s: {stderr}"
                        )
                        time.sleep(smbHelp.CIFS_MOUNT_RETRY_DELAY)
                        continue
                    raise RuntimeError(f"Failed to mount configured CIFS mount {target}: {stderr}") from e

    @staticmethod
    def mountConfiguredManagedCIFSWithRecovery(
        mounts:list[tuple[str, str]],
        *,
        allow_samba_restart:bool,
    )->None:
        """Mount affected managed CIFS shares with one full smbd recovery retry.

        Established connections on older Samba versions can survive a successful
        reload/close-share sequence. Only when the first managed remount really
        fails do we restart smbd once and retry the still-unmounted targets.
        """
        try:
            smbHelp.mountConfiguredManagedCIFS(mounts)
            return
        except RuntimeError as first_error:
            if not allow_samba_restart or not mounts:
                raise
            log.warning(
                "Managed CIFS remount failed after Samba reload/close-share; "
                f"performing one full smbd restart recovery: {first_error}"
            )
            if not restartSambaService():
                raise RuntimeError(
                    f"Managed CIFS remount failed and Samba restart recovery failed: {first_error}"
                ) from first_error

            mounted_targets = {
                target for _, target in smbHelp.getMountedManagedCIFS()
            }
            retry_mounts = [
                item for item in mounts if item[1] not in mounted_targets
            ]
            if not retry_mounts:
                log.info(
                    "All affected managed CIFS targets are mounted after Samba restart."
                )
                return
            try:
                smbHelp.mountConfiguredManagedCIFS(retry_mounts)
            except RuntimeError as retry_error:
                raise RuntimeError(
                    "Managed CIFS remount still failed after one full Samba restart: "
                    f"{retry_error}"
                ) from retry_error

    @staticmethod
    def closeQueuedSambaShares()->bool:
        """Close established connections only for managed shares changed in this batch.

        Samba reloads do not change parameters of already established service
        connections. Closing the affected managed share after reload guarantees
        that the next local CIFS mount negotiates the new access mode without
        disconnecting unrelated Samba shares.
        """
        for share_name in sorted(smbHelp.toCloseShares):
            if not share_name.startswith("sftp_mount_"):
                log.error(f"Refusing to close unmanaged Samba share {share_name}.")
                return False
            log.info(f"Closing established Samba connections for managed share {share_name}.")
            try:
                proc = subprocess.run(
                    ["smbcontrol", "smbd", "close-share", share_name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE
                )
            except OSError as e:
                log.warning(f"smbcontrol could not be executed ({e}); a Samba restart is required to refresh managed share connections.")
                return False
            if proc.returncode != 0:
                stderr = proc.stderr.decode().strip() if proc.stderr else f"return code {proc.returncode}"
                log.warning(f"Failed to close managed Samba share {share_name}: {stderr}")
                return False
        return True

    @staticmethod
    def prepareConfiguredMountpointDirectories(targets:set[str])->None:
        """Prepare unmounted CIFS targets so hidden stale data cannot be created.

        Linux permits mounting over a non-empty directory, but doing so hides its
        underlying data. Managed SFTP CIFS targets are therefore required to be
        empty while unmounted and root-owned/non-writable before remounting.
        """
        for target in sorted(targets):
            if not os.path.exists(target):
                os.makedirs(target, exist_ok=True)
            if not os.path.isdir(target):
                raise RuntimeError(f"Managed CIFS target is not a directory: {target}")
            if os.listdir(target):
                raise ManagedCIFSTargetNotEmptyError(target)
            try:
                os.chown(target, 0, 0)
                os.chmod(target, 0o555)
            except Exception as e:
                raise RuntimeError(f"Failed to secure managed CIFS target {target}: {e}") from e

    @staticmethod
    def removeQueuedMountpointDirectories(preserve_targets:set[str]|None=None)->bool:
        """Odstraní obsolete prázdné mountpoint adresáře až po odmountování CIFS.

        Cíl, který je stále přítomen ve výsledném /etc/fstab, mohl být v témže
        batchi odstraněn a znovu vytvořen (typicky změna RO/RW nebo real path).
        Takový adresář se nesmí smazat z fronty ``toRemove``.
        """
        success = True
        preserve = preserve_targets or set()
        for mnt in list(smbHelp.toRemove):
            if mnt in preserve:
                log.info(f"Keeping mount point directory {mnt}; it is present in final CIFS configuration.")
                continue
            if os.path.isdir(mnt):
                log.info(f"Removing mount point directory {mnt}.")
                try:
                    os.rmdir(mnt)
                    log.info(f"Mount point directory {mnt} removed successfully.")
                except Exception as e:
                    success = False
                    log.error(f"Failed to remove mount point directory {mnt}: {e}")
                    log.exception(e)
        smbHelp.toRemove.clear()
        return success

    @staticmethod
    def finalizeMountpointChanges()->bool:
        """Dokončí Samba/CIFS změny v bezpečném pořadí jako jednu transakci.

        Po úpravách smb.conf a /etc/fstab odmountuje pouze targety dotčené
        aktuální dávkou. Nezměněné loopback CIFS mounty zůstávají připojené,
        takže Apply nového pointu neselže na jejich otevřeném CWD.
        """
        smbHelp.lastError = None
        smbHelp.lastRecoveryError = None
        pending = smbHelp.requireSambaRestart or bool(smbHelp.toMount) or bool(smbHelp.toRemove)
        try:
            # Even an unchanged Apply skips already-mounted points. Upgrade their
            # persistent fstab entries here at the outermost batch boundary.
            migrated = smbHelp.migrateManagedCIFSBootDependencies()
            if not pending:
                if migrated and not smbHelp.reloadSystemdDaemon():
                    raise RuntimeError("Failed to reload systemd after CIFS boot dependency migration.")
                smbHelp.reconcileAllManagedCIFS(
                    allow_samba_restart=True,
                    settle_timeout=0.0,
                )
                log.info(
                    "Samba/CIFS post-processing: no pending config changes; "
                    "global managed mount invariant is healthy."
                )
                return True

            mounted_mounts = smbHelp.getMountedManagedCIFS()
            configured_mounts = smbHelp.getConfiguredManagedCIFS()
            configured_targets = {target for _, target in configured_mounts}
            affected_targets = smbHelp.getBatchAffectedCIFSTargets(
                mounted_mounts,
                configured_mounts
            )
            affected_configured_mounts = [
                item for item in configured_mounts if item[1] in affected_targets
            ]
            affected_configured_targets = {
                target for _, target in affected_configured_mounts
            }
            unchanged_mounted_count = sum(
                1 for _, target in mounted_mounts if target not in affected_targets
            )
            log.info(
                "Samba/CIFS batch affects "
                f"{len(affected_targets)} target(s); "
                f"{unchanged_mounted_count} unchanged mounted target(s) stay connected."
            )

            smbHelp.unmountManagedCIFS(mounted_mounts, affected_targets)

            if not smbHelp.removeQueuedMountpointDirectories(configured_targets):
                raise RuntimeError("Failed to remove one or more obsolete mountpoint directories.")

            smbHelp.prepareConfiguredMountpointDirectories(affected_configured_targets)

            if smbHelp.requireSambaRestart:
                if not reloadSambaService():
                    raise RuntimeError("Failed to reload or restart Samba service.")
                if not smbHelp.closeQueuedSambaShares():
                    log.warning("Targeted Samba share close failed; falling back to full smbd restart.")
                    if not restartSambaService():
                        raise RuntimeError("Failed to restart Samba after managed share close failure.")

            if not smbHelp.reloadSystemdDaemon():
                raise RuntimeError("Failed to reload systemd after CIFS fstab changes.")

            smbHelp.mountConfiguredManagedCIFSWithRecovery(
                affected_configured_mounts,
                allow_samba_restart=smbHelp.requireSambaRestart,
            )
            # A Samba restart/reload can drop loopback CIFS mounts that were not
            # part of this batch. The transaction is not successful until the
            # complete final fstab-managed set matches the live mount table.
            smbHelp.reconcileAllManagedCIFS(
                allow_samba_restart=True,
                settle_timeout=0.0,
            )
            log.info(
                "Samba/CIFS mountpoint transaction completed successfully with "
                "the global managed mount invariant verified."
            )
            return True
        except Exception as e:
            smbHelp.lastError = e
            log.error(f"Samba/CIFS mountpoint transaction failed: {e}")
            log.exception(e)
            # Availability recovery is best-effort but safety remains fail-closed:
            # reconcile refuses non-empty targets and unexpected live mounts.
            try:
                smbHelp.reconcileAllManagedCIFS(
                    allow_samba_restart=True,
                    settle_timeout=0.0,
                )
            except Exception as recovery_error:
                smbHelp.lastRecoveryError = recovery_error
                log.critical(
                    "Managed CIFS availability recovery after failed transaction "
                    f"also failed: {recovery_error}"
                )
                log.exception(recovery_error)
            return False
        finally:
            smbHelp.requireSambaRestart = False
            smbHelp.toMount.clear()
            smbHelp.toRemove.clear()
            smbHelp.toCloseShares.clear()

    @staticmethod
    def waitSambaAlive(timeout: float = 5.0, interval: float = 0.1) -> bool:
        """
        Počká, až bude Samba (smbd) skutečně připravena.
        Na systemd hostu vyžaduje současně active službu i TCP handshake na 445;
        pokud systemctl nelze spustit, použije TCP jako kompatibilní fallback.
        """
        end = time.time() + timeout

        while time.time() < end:
            service_active: bool | None = None
            try:
                proc = subprocess.run(
                    ["systemctl", "is-active", "--quiet", "smbd"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                service_active = proc.returncode == 0
            except OSError:
                service_active = None

            if service_active is False:
                time.sleep(interval)
                continue

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(interval)
            try:
                sock.connect(("127.0.0.1", 445))
                sock.close()
                log.debug(
                    "Samba is ready: service active/unknown and TCP 445 accepted."
                )
                return True
            except Exception:
                sock.close()

            time.sleep(interval)

        log.warning(f"Samba did not become ready within {timeout}s.")
        return False
    

def initEnsureSamba():
    """Inicializuje potřebné nastavení pro Samba SFTP mount pointy.
    Zajistí existenci uživatele, credentials souboru a konfigurace Samba pro načítání uživatelských conf souborů.
    Raises:
        RuntimeError: pokud dojde k chybě při inicializaci
    """
    global __INIT_DONE__
    with __INIT_LOCK__:
        if __INIT_DONE__:
            return

        err=[]
        if not smbHelp.checkSambaInstalled():
            err.append("Samba is not installed on this system.")

        if not smbHelp.checkCIFSInstalled():
            err.append("CIFS utilities are not installed on this system.")

        if err:
            raise RuntimeError(" ; ".join(err))

        try:
            pwd.getpwnam(SMB_SFT_USER)
            unix_exists = True
        except KeyError:
            unix_exists = False
        samba_exists = smbHelp.sambaPassdbUserExists()
        credential_exists = os.path.exists(SMB_CRED_FILE)

        if not credential_exists and (unix_exists or samba_exists):
            raise RuntimeError(
                "Samba SFTP service account already exists but its managed credential file is missing; "
                "refusing to generate a replacement automatically."
            )

        password, _ = smbHelp.ensureSambaCredFile()
        smbHelp.ensureSambaUserExists(password)
        __INIT_DONE__ = True
    
def validateSambaConfig()->bool:
    """Validate the current Samba configuration before reload/restart."""
    testparm = shutil.which("testparm")
    if testparm is None:
        for fallback in ("/usr/bin/testparm", "/usr/sbin/testparm"):
            if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
                testparm = fallback
                break
    if testparm is None:
        log.error(" < Cannot validate Samba config: testparm was not found.")
        return False
    try:
        proc = subprocess.run(
            [testparm, "-s"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as e:
        log.error(f" < Failed to execute Samba config validation: {e}")
        return False
    if proc.returncode != 0:
        stderr = proc.stderr.decode(errors="replace").strip() if proc.stderr else f"return code {proc.returncode}"
        log.error(f" < Samba configuration validation failed: {stderr}")
        return False
    return True


def restartSambaService()->bool:
    """Restartuje samba službu pouze po úspěšné validaci konfigurace.
    Returns:
        bool: True pokud byl restart úspěšný, False pokud došlo k chybě
    """
    SRVNM="Samba"
    SRV="smbd"

    log.info(f"Restarting {SRVNM} service")
    if not validateSambaConfig():
        log.error(" < Refusing to restart Samba with invalid configuration.")
        return False

    s=c_service(SRV)
    if s.exists() is False:
        log.error(f" < {SRVNM} - {SRV} service does not exist on this system.")
        return False
    if s.running():
        log.info(f" - Stopping {SRVNM} - {SRV} service before restart.")
        if not s.restart():
            log.error(f" < Failed to stop {SRVNM} - {SRV} service before restart.")
            return False
    else:
        log.info(f" - {SRVNM} - {SRV} service is not running. Starting it.")
        if not s.start():
            log.error(f" < Failed to start {SRVNM} - {SRV} service.")
            return False
    # počkat než samba naběhne
    if not smbHelp.waitSambaAlive(5.0, 0.2):
        log.error(f" < {SRVNM} - {SRV} service did not become ready after restart.")
        return False
    time.sleep(1)  # počkáme chvilku, ať se systém stabilizuje
    log.info(f"< {SRVNM} service restarted successfully.")
    return True

def reloadSambaService()->bool:
    """Načte změny konfigurace smbd bez přerušení relací; při nepodporovaném reloadu použije restart."""
    SRV = "smbd"
    if not validateSambaConfig():
        log.error(" < Refusing to reload Samba with invalid configuration.")
        return False
    service = c_service(SRV)
    if service.exists() is False:
        log.error(" < Samba - smbd service does not exist on this system.")
        return False
    if not service.running():
        log.info("Samba - smbd is not running; starting it instead of reloading.")
        return restartSambaService()

    log.info("Reloading Samba - smbd configuration.")
    proc = subprocess.run(
        ["systemctl", "reload", SRV],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    if proc.returncode == 0:
        log.info("Samba configuration reloaded successfully.")
        return True

    stderr = proc.stderr.decode().strip() if proc.stderr else f"return code {proc.returncode}"
    log.warning(f"Samba reload failed ({stderr}); falling back to a full restart.")
    return restartSambaService()

def makeShareNameSafe(name:str,username:str,prefixAdd:bool=True)->str:
    """Převede jméno na bezpečné pro použití jako Samba share name.
    Args:
        name (str): původní jméno použité jako základ pro sftp
        username (str): jméno uživatele
        prefixAdd (bool): pokud je True, přidá na začátek "sftp_mount_"
    Returns:
        str: bezpečné jméno pro Samba share
    """
    rgx = re.compile(r'[^a-zA-Z0-9_.-]')
    safe_name=rgx.sub('_', name)
    safe_user=rgx.sub('_', username)
    safe_name=f"{safe_user}_{safe_name}"
    if prefixAdd:
        safe_name=f"sftp_mount_{safe_name}"
    return safe_name

def removeSharePoint(for_user:str, mp:sftpUserMountpoint)->None:
    """Odebere mount point ze Samba konfigurace.
    Args:
        mp (sftpUserMountpoint): instance mount pointu
    Raises:
        RuntimeError: pokud dojde k chybě při odebírání mount pointu
    """
    share_base_name=mp.mountName
    
    log.info(f"Removing Samba SFTP mount point for share {share_base_name}.")
    cifs_path=smbHelp.getCIFSpath(share_base_name, for_user)
    
    if smbHelp._batchDepth <= 0 and smbHelp.isMounted(share_base_name, for_user):
        # umount it
        log.info(f"Unmounting Samba SFTP mount point {mp.mountPath} before removal.")
        try:
            import subprocess
            subprocess.run([
                "umount",
                mp.mountPath
            ], check=True)
        except subprocess.CalledProcessError as e:
            msg=f"Failed to unmount Samba SFTP mount point {mp.mountPath} before removal: {e}"
            log.error(msg)
            log.exception(e)
            raise RuntimeError(msg)
    
    # odstranění konfigu z fstab
    log.info(f" - Removing fstab CIFS config for Samba SFTP mount point {share_base_name}.")
    if not smbHelp.removeFstabCIFScfg(share_base_name, for_user):
        msg=f"Failed to remove fstab CIFS line for Samba SFTP mount point {share_base_name}."
        log.error(msg)
        raise RuntimeError(msg)
    
    # odstranění konfigu ze samba
    log.info(f" - Removing Samba SFTP mount point configuration for share {share_base_name}.")
    smbHelp.removeSambaSharePoint(share_base_name, for_user)
        
    smbHelp.requireSambaRestart = True
    smbHelp.toRemove.append(mp.mountPath)
    smbHelp.toCloseShares.add(makeShareNameSafe(share_base_name, for_user, True))
    log.info(f"< Samba SFTP mount point for share {share_base_name} removed successfully.")
    
  
# base_share_name:str, source:str, target:str, forceUser:str, forceGrp:str)->str:
def ensureMountpoint(for_user:str, mp:sftpUserMountpoint)->str:
    """Zajistí existenci konfigu, uživatele a mountpointu pro Samba SFTP share. A samozřejmě že je i připojen
    Args:
        for_user (str): uživatel, pro kterého je mount point určen
        mp (sftpUserMountpoint): instance mount pointu
    Returns:
        str: cesta k mount pointu
    Raises:
        RuntimeError: pokud dojde k chybě při zajišťování mount pointu
    """
    
    try:
        if not isinstance(mp, sftpUserMountpoint):
            raise RuntimeError("Invalid mount point instance provided.")
        
        base_share_name=mp.mountName
        source=mp.realPath
        target=mp.mountPath        
        log.info(f"Ensuring Samba SFTP mount point configuration for share {base_share_name}.")
        initEnsureSamba()
        # získáme informace username a groupname z realpath
        forceUser, uid = mp.forUser()
        forceGrp, gid = mp.forGroup()        
        
        if mp.pathExists() is False:
            raise RuntimeError(f"Mount point path does not exist: {mp.mountPath}")
        if not mp.mountExists():
            log.info(f"Creating mount point directory: {mp.mountPath}")
            try:
                os.makedirs(mp.mountPath, exist_ok=True)
                # The unmounted target must not be writable by the SFTP user;
                # otherwise data can be created underneath the CIFS mount and
                # become hidden while the share is mounted.
                os.chown(mp.mountPath, 0, 0)
                os.chmod(mp.mountPath, 0o555)
            except Exception as e:
                msg=f"Failed to create mount point directory {mp.mountPath}: {e}"
                log.error(msg)
                log.exception(e)
                raise RuntimeError(msg)
        
        if mp.isMountpointPathsOK() is False:
            raise RuntimeError("Mount point paths are not OK.")
                
        log.info(f" - Ensuring Samba SFTP mount point for share {base_share_name} at target {source}.")
        # vytvoří sourcePath  > //localhost/sftp_mount_user_sharename
        smbHelp.ensureSambaSharePoint(
            source,
            for_user,
            base_share_name,
            forceUser,
            forceGrp,
            rw=mp.rw,
            my=mp.my
        )
        smbHelp.requireSambaRestart = True
        
        log.info(f" - Ensuring fstab CIFS config for Samba SFTP mount point {base_share_name}.")
        if not smbHelp.ensureFstabCIFScfg(for_user, base_share_name, forceUser,forceGrp, target):
            msg=f"Failed to ensure fstab CIFS line for Samba SFTP mount point {base_share_name}."
            log.error(msg)
            raise RuntimeError(msg)
        
        # check mounted
        log.info(f" - Ensuring Samba SFTP mount point {base_share_name} is mounted.")
        cifs_path=smbHelp.getCIFSpath(base_share_name, for_user)
        if smbHelp.isMounted(base_share_name, for_user):
            log.info(f"< Samba SFTP mount point {cifs_path} is already mounted.")
            # už je namountováno
            return cifs_path
        
        smbHelp.toMount.append(cifs_path)        
    except Exception as e:
        msg = f"Failed to ensure Samba SFTP mount point: {e}"
        log.error(msg)
        log.exception(e)
        log.info(" - Cleaning up Samba SFTP")
        raise RuntimeError(msg) from e

    log.info(f"< Samba SFTP mount point {cifs_path} prepared successfully.")
    return cifs_path
    
def postEnsureAllMountpoints()->bool:
    """Dokončí připravené Samba/CIFS změny, nebo je odloží do konce aktivní dávky."""
    if smbHelp._batchDepth > 0:
        log.info("Samba/CIFS post-processing deferred until the active batch is complete.")
        return True
    return smbHelp.finalizeMountpointChanges()

def postRemoveAllMountpoints()->bool:
    """Dokončí odebrání mountpointů až na hranici aktivní CIFS dávky.

    Uvnitř batch transakce se nesmí fyzicky odmountovávat ani mazat adresáře;
    stejné cílové místo může být ještě v témže průchodu znovu vytvořeno.
    """
    if smbHelp._batchDepth > 0:
        log.info("Samba/CIFS removal post-processing deferred until the active batch is complete.")
        return True
    return smbHelp.finalizeMountpointChanges()