# BFME Installer

Gets Battle for Middle-earth running on Linux: it sets up one shared environment for the community programs a player chooses (the AIO Launcher with the Arena, Age of the Ring, or both), then lets players open them. Everything here is named for players, not for the script that does the work.

## Language

**Setup**:
The one-time job of preparing the game environment and installing the programs the player chose, finished when all of them are installed. A setup can be paused and resumed.
_Avoid_: Install (for the whole job), provisioning, bootstrap

**Wizard**:
The app's window, which walks a player through the setup and, once it is complete, shows the home screen.
_Avoid_: Installer window, GUI

**Start page**:
The wizard's first page for a new setup, where the player chooses which programs to install. Nothing is installed by default.
_Avoid_: Welcome page, install page

**Home screen**:
The wizard's page once the setup is complete. It shows the programs that are installed, each with a button to open it, plus quick-launch buttons to play installed games offline.
_Avoid_: Dashboard, finish page, manager

**Programs page**:
The wizard's page where a player installs a program they skipped, or removes one they no longer use.
_Avoid_: Manage page, store, settings

**Program**:
Something the wizard installs and opens: the AIO Launcher, the Arena or Age of the Ring. The player chooses programs; the wizard prepares the game environment for them.
_Avoid_: App (that is the BFME Installer itself), component, package

**Remove**:
Taking one program out of the game environment: its files and its shortcut go, and the games and the other programs stay. Not the same as Reset.
_Avoid_: Uninstall, delete

**Shortcut**:
A program's entry in the player's application menu. It exists exactly while that program is installed: added when the program is installed, removed when the program goes.
_Avoid_: Menu entry, desktop file, launcher entry (the AIO Launcher is a program)

**AIO Launcher**:
The All-in-One Launcher, the community program where players install, patch and start the games. Never shortened to "the Launcher": Age of the Ring has a launcher of its own, so that could mean either. "All-in-One Launcher" is the same program's full name, for where a full name reads better (the start page, the menu shortcut).
_Avoid_: Launcher (on its own), AIO (on its own), Game launcher

**Arena**:
The Online Arena, the program for multiplayer matches, always started on its own and never from the AIO Launcher's Multiplayer tab. It plays the games the AIO Launcher installs, so it is not a choice of its own: it comes with the AIO Launcher.
_Avoid_: Multiplayer client

**Age of the Ring**:
A large community mod with its own launcher and its own copy of the games, downloaded from ModDB by the app. A choice of its own, and it does not need the AIO Launcher or the Arena.
_Avoid_: AotR (in anything a player reads)

**Game environment**:
The private, Windows-like folder shared by the programs and every installed game. Deleting it deletes the installed games.
_Avoid_: Prefix, Wine prefix, bottle

**Game folder**:
The folder where one game is installed inside the game environment, such as BFME 2. The maps and settings the game makes on its first start live in a separate user-data folder; the home screen opens both.
_Avoid_: Install directory, game directory

**Runner**:
The compatibility layer that runs Windows programs, Proton by default.
_Avoid_: Wine (when Proton is meant), emulator

**System check**:
One test of whether the computer, or the game environment, has what the setup and the programs need, with a result of ok, warning or failed, and a fix command when the player can run one.
_Avoid_: Doctor (the script's own word), diagnostic, health check

**Settings**:
The page of the wizard where a player runs system checks again, changes the graphics, copies a report, opens the logs, or repairs or resets the game environment.
_Avoid_: Troubleshoot (its old name), Preferences, Doctor, diagnostics

**Reset**:
Deleting the game environment, including every installed game, so the setup starts again. Downloads and the runner are kept.
_Avoid_: Reinstall, repair, remove (that is one program)

**Repair**:
Fixing a damaged setup without deleting the game environment. Not the same as Reset.
_Avoid_: Reset, reinstall

**Release**:
A published version of the BFME Installer. The app can tell when a newer release exists and install it itself.
_Avoid_: Build, update package
