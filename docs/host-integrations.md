# Host, systemd, UART a Git

[Mapa JBLibs](../MODULES.md) určuje vlastníka API. Systémové sondy a správa
serveru počítají s Linuxem. Přenositelné rozhraní terminálu mohou používat
také nativní Windows aplikace podle [příručky terminálu](../term.md).

## Identita hostu a konfigurace

`machine_info.c_machine_info` sesbírá údaje z `hostnamectl`.
`load_info()` naplní instanci informacemi o názvu a identitě stroje,
verzi OS, jádru, architektuře a hardwaru. Stav chyby je dostupný v `err`.
Údaje popisují prostředí, ve kterém dotaz běží. V kontejneru nebo WSL se
nemusí shodovat s identitou fyzického hostu.

Pro rozhraní a naslouchající porty použij
[`helper.getInterfaces()` a `getListeningPorts()`](../helper.md).
Zachovávej rozdíl mezi původními poli jedné adresy a seznamy všech
IPv4/IPv6 adres, pokud volající zobrazuje více kandidátů. Efektivní SSH
porty řeší [SSH vrstva](accounts-ssh.md). Diskové údaje vlastní
[příručka úložiště](storage.md).

[helper.md](../helper.md) popisuje jazyk, načtení konfigurace, logování,
spouštění příkazů a práci s prostředky aplikace. Hostitelská aplikace má
splnit [logovací kontrakt](../Readme.md#povinná-konfigurace-hostitelské-aplikace)
před prvním importem, který inicializuje logger.

Pro starší sekční formát použij [Configurator](../configurator.md).
Pro typovaný návrh změn hostů použij [Desired-State](../desired_state.md).
[JBEncode](../JBEncode.md) popisuje kompatibilitu s existujícím kódovaným
formátem. [JBJH](../jbjh.md) vlastní obecné převody a validaci hodnot.

## Služby a časovače

[systemdService](../systemdService.md) poskytuje `c_service` a `c_timer`.
Společný `c_unit` a typy `c_service_status` a `c_timer_status` dávají
načtený runtime stav, identitu jednotky a stav instalace.

- `available_service_actions(service, status)` vybírá smysluplné volby
  pro terminál. `run_service_action(service, action)` provede ověřenou
  operaci. Menu doplňuje vlastní potvrzení a popis dopadu na host.
- Povolení při startu a okamžitý běh mají samostatný význam.
  Pro běžnou změnu autostartu použij odpovídající servisní operaci.
  Volby, které mají službu také spustit nebo zastavit, musí tuto změnu
  vyjádřit záměrně.
- `resetFailed()` vymaže stav failed a stav přečte zpět. Slouží pro
  obnovu příznaku po řešení chyby, nikoli k aktivaci služby.
- Pokud čteš stav po změně, posuzuj aktuální stav z nové sondy,
  protože konvence historických metod a jejich návratových hodnot se liší.
  Pro menu používej nadstavbu `run_service_action()`.
- Dohled nad konfigurací a ověření závislých zdrojů patří konkrétní
  aplikaci. Například PHP Manager před zásahem kontroluje vlastní konfiguraci FPM.

Podrobnosti o šablonách, vytváření jednotek, stavu a timer jednotkách jsou
v [referenci systemd](../systemdService.md).

## UART tester

[UART tester](../uart_tester.py) propojuje sériové rozhraní a terminálový
příkazový režim. Dostupnost portu, práva k zařízení, zapojení a volbu
druhého konce ověřuje volající. Při otevření portu potřebuje instalované
`pyserial` nebo dostupný kompatibilní import sériového modulu.

| API | Kontrakt |
|---|---|
| `runAs(port, baudrate=..., transmitter=..., ...)` | Aplikační vstup. Otevře port, vybere vysílání nebo příjem, řídí jejich lifecycle a na konci se pokusí port zavřít. Vrací `None` nebo chybový text. |
| `build_arg_parser()`, `main(argv)` | Samostatná příkazová vrstva používá stejný backend. Volby zahrnují port, baudrate, paritu, délku slova, stopbity a časový limit. |
| `serialGet(...)` | Vrací otevřenou sériovou instanci nebo chybový text. Při přímém volání je za zavření odpovědný volající. |
| `receiver_mode(ser)`, `transmitter_mode(ser)` | Pracují s již otevřeným portem. `transmiter_mode` je zachovaný kompatibilní název. |
| `build_test_command()`, `parse_command()`, `validate_test_params()` | Sdílí příkaz testu v podobě `test64n1`, tedy délku dat a opakování. Parser vrací dvojici s možnými `None`. Validace vrátí chybový text nebo `None`. |
| `run_test(...)`, `send_and_wait_for_response(...)` | Provedou přenos a kontrolu odpovědi. Výsledkem je stav jednotlivých pokusů, u neplatných parametrů chybový text. |
| `generate_test_text()`, `get_hash128()` | Sestaví testovací data a identifikátor integrity testovací zprávy. |
| `init_history()`, `header()`, `cls()`, `print_help()` | Stávající pomocné vstupy vysílací konzole. Pro vlastní konzoli použij [input.terminal](input-format.md). |

Výchozí parametry sériového spojení jsou 19200 baud, 8 datových bitů,
bez parity a 1 stopbit. Oba konce musejí souhlasit na transportních
parametrech. `serial_timeout` řídí dílčí čtení sériového portu. Čekání
na odpověď testu má vlastní časový limit.

## Git

[git.git](../git.py) je historický helper pro obecnou aktualizaci
repozitáře. Cesta má vést k checkoutu s adresářem `.git`.
Volitelný `user` volí účet pro provedení příkazů. Podle stavu upstreamu
porovnává přesný výsledek fetch s lokálním HEAD.

- `check(path, user)` provede `fetch`, zkontroluje submoduly a vrací
  `True` při nalezené změně. Chybějící cesta či očekávaný tvar repozitáře
  vyvolá `FileNotFoundError`. `False` může znamenat aktuální stav
  nebo neúspěšnou síťovou/Git sondu, jejíž důvod se zapisuje do logu.
  Fetch může změnit lokální Git metadata.
- `update(path, user, onFinish)` volá kontrolu, podle ní provede `pull`
  a pokouší se synchronizovat a aktualizovat submoduly proti jejich remote.
  Při aplikovaném pullu volá callback s účtem a cestou. Chybný pull
  vrátí text, cesta bez zjištěné změny nebo s dokončeným pullem
  vrací `None`. Stav submodulů a jejich případné chyby je třeba ověřit
  zvlášť, pokud na jejich přesném commitu závisí běh.

Pro vydání SysApps platí jeho standardní updater s přesným release tagem,
ověřeným SHA a připnutými submoduly. Tento obecný pomocník má jiný účel.

## Pošta

[mail.md](../mail.md) popisuje `SmtpSettings`, sestavení zprávy,
přílohy `MailAttachment` a `ZipItem` a samostatnou operaci
`send_message()`. Volající vlastní rozhodnutí o odeslání a vstupní
konfiguraci SMTP. U dávkové práce odděl sestavení zprávy od jejího odeslání.
