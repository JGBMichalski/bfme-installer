# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- You can force-close hung games and programs in the game environment with **Stop** on a running program card on the home screen or **Stop running programs** in Settings.
- **Repair game environment** in Settings (and a **Repair** button on Arena overlay warnings) checks Proton, reapplies registry settings, restores the Arena overlay, clears the DXVK shader cache, clears stale install markers, and refreshes menu shortcuts without deleting installed games, Age of the Ring, or saves.
- The running setup page now reports download progress for the AIO Launcher, the Arena and tools, displays transferred size and estimated time remaining alongside download speed, and adds a collapsible **Show details** live log drawer.
- You can now launch installed BFME, BFME 2, and Rise of the Witch-king games directly for offline play from the home screen, and **Game folders** shows a reminder not to switch patches in the AIO Launcher after installing a game.

### Fixed

- `BFME_EXTRA_ENV` in `config.env` now preserves spaces and quoting when reading and saving, treats `DXVK_HUD=0` (or empty/`none`/`false`) as off while preserving custom `DXVK_HUD` flags when enabling the FPS counter, and Settings now disables **Show FPS** with an explanation when OpenGL is active.
- **Copy diagnostics**, Flatpak update checks, and disk-space measurements no longer freeze the window; diagnostics now include Age of the Ring, tools, active settings, and Arena troubleshooting files while automatically redacting your home folder path; and the missing 32-bit runtime help now points to the real installer URL.
- Choosing the dedicated or integrated graphics card now works properly on computers without an NVIDIA card (such as Intel or AMD integrated graphics paired with an AMD dedicated card), and Vulkan detection now checks the graphics card you chose.
- Opening a program now shows setup errors on its card and tool row, displays download status while the Arena updates on launch, avoids false quick-exit warnings after normal play sessions, and returns the program's exit status from menu shortcuts.
- Stopping setup or closing the window while setup is running now ends active installers, unpacking, game environment setup, and download verification promptly without leaving background processes or temporary folders behind.

## [3.2.0]

### Added

- You can install Age of the Ring from an existing `.zip` file you already downloaded (on the start page, with **Use file...** on the Programs page, or if a download fails). The app never deletes your file.

### Fixed

- Interrupted or truncated downloads now keep their partial file and resume where they left off instead of failing checksum verification and resetting to 0%.

## [3.1.0]

### Added

- You can choose a custom location for the game environment and downloads (such as an external drive formatted with a Linux filesystem) on the start page or in Settings, or set `BFME_STORAGE_DIR` in `config.env`.
- Settings can edit entries in a game's `Options.ini` directly.

## [3.0.2]

### Added

- A system check says whether the Arena's in-game overlay is ready.

### Changed

- **Troubleshoot** is now **Settings**, and its button is a gear instead of a lifebuoy.

### Fixed

- The Arena can start games and replays with OpenGL graphics too.
- After switching from OpenGL to Vulkan, the games use DXVK. Before, they kept using OpenGL if the game environment was set up with it.

## [3.0.1]

### Added

- **Copy diagnostics** says whether the Arena's in-game overlay can start, and why not.

### Fixed

- The Arena fix from 3.0.0 now applies whenever you open any program, so it also works when the Arena is started from the AIO Launcher's Multiplayer tab.

## [3.0.0]

### Added

- The app downloads Age of the Ring from ModDB itself. `BFME_KEEP_AOTR_DOWNLOAD=1` in `config.env` keeps the zip.
- The running page shows the download speed.
- Troubleshoot can choose the graphics card on a computer with two, show an FPS counter, and open the settings file.
- After an update, the app shows what changed, and **Restart** starts the new version.

### Changed

- The menu shortcut of a program that is no longer installed installs it again.
- Applying the game environment's settings and switching between Vulkan and OpenGL take seconds instead of about a minute.
- Error messages no longer ask you to run terminal commands.
- Age of the Ring sizes match version 10.0.0: about 19 GB to download and 47 GB of free space to install.
- **Stop now** works like Cancel: downloads, unpacking and installers stop at once.

### Removed

- Choosing an Age of the Ring file you downloaded in your browser. The app always downloads it.
- The terminal script (`bfme-linux-setup.sh`). Use the app.
- The system Wine option and its `config.env` settings. The setup always uses Proton.
- Desktop notifications.

### Fixed

- The Arena can start games, connection tests and replays again, instead of failing with "A task was canceled". This needs Vulkan graphics.
- The AIO Launcher's setup log is no longer deleted with its old logs.
- DXVK's fix for slowdowns in BFME 2 and Rise of the Witch-king now applies.

## [2.1.0]

### Added

- A **Graphics** switch in Troubleshoot, and `graphics vulkan|opengl` in the setup script, for older graphics cards that work better without Vulkan. OpenGL uses WineD3D and needs no extra download; switching back to Vulkan installs nothing either.
- A **Tools** heading on the Programs page. It installs, opens and removes Workshop Studio and Mission Control from bfmeladder.com.
- The Arena's log now holds Wine's errors, its unimplemented calls and the DLLs the Arena and the games load, so a game that fails to start from the Arena can be traced. Set `WINEDEBUG` or `BFME_EXTRA_ENV` to change it.
- **Copy diagnostics** adds the Arena's newest error file, and for each installed game whether the Arena's `dinput8.dll` is in its folder and the end of `arenaapilog.txt`, plus the Wine errors in the Arena's log. The Arena's login files are never read.
- The first setup picks OpenGL when no graphics card supports Vulkan 1.3. The system check and **Copy diagnostics** show the card found.

### Changed

- Ported over the Python test suite to pytest to better support future python migration.

## [2.0.2]

### Added

- **Copy diagnostics** reports the distribution, desktop, X11 or Wayland session, graphics card and NVIDIA driver, which display and graphics problems depend on.

## [2.0.1]

### Fixed

- The Flatpak installer reads the active GPU drivers from Flatpak and installs the matching 64-bit and 32-bit Vulkan/GL extensions for each one. Ported from [#4](https://github.com/JGBMichalski/bfme-installer/pull/4).
- The Flatpak accepts the `25.08-extra` branch of the 32-bit GL extension. Ported from [#4](https://github.com/JGBMichalski/bfme-installer/pull/4).

## [2.0.0]

### Added

- A **Programs** page, reached with the download arrow in the top right corner of the home screen. It lists the AIO Launcher, the Arena and Age of the Ring.
- A `remove <launcher|arena|aotr>` command in the setup script, which does the same.
- A start page where you choose what to install: the All-in-One Launcher (with the Arena), Age of the Ring, or both.
- `prepare` and `launcher-install` commands in the setup script. `install` still does both.
- The `shortcuts` command removes the shortcuts of programs that are no longer installed, as well as writing the missing ones.

### Changed

- The home screen shows only the programs you installed. The cards for the others, with their **Install** buttons, are gone: **Install** is on the Programs page.
- **Game folders** and **Troubleshoot** are now icon buttons in the top right corner of the page, under the title bar (a folder, and a lifebuoy), instead of buttons under the cards.
- The setup counts as complete when the game environment is ready and at least one program is installed, not only when the AIO Launcher and the Arena both are.
- The Flatpak no longer adds shortcuts for the AIO Launcher, the Arena and Age of the Ring to your application menu when you install it. The app adds each one when you install that program and removes it when the program goes, so only **BFME Installer** is in your menu until you install something. Reset removes them all.
- The AIO Launcher, the Arena and Age of the Ring show their own pictures instead of generic icons.
- The Game folders page has a group for Age of the Ring.
- The Game folders page lists only the games that are installed. Before, each missing game had a heading that said "Not installed". With none installed, the page says so.
- The Cancel button also stops before the next program when it is pressed during the last step of one.
- The icon of BFME Installer itself, in your menu and on its window, is now the Battle for Middle-earth II icon.

## [1.1.1]

### Added

- An Age of the Ring menu entry. In the Flatpak it opens the wizard on the Age of the Ring install page when the mod is not installed. Without the Flatpak it appears once the mod is installed.

### Changed

- The project is now licensed under GPL-3.0-or-later instead of MIT. Earlier releases stay under MIT.

## [1.1.0]

### Added

- Age of the Ring, an optional install.

### Changed

- The three home screen cards use the same button style.
- Reset game environment now says it also deletes Age of the Ring, and cannot start while Age of the Ring is running.

## [1.0.3]

### Changed

- The home screen no longer shows the "Installed: …" line once a game is installed.

## [1.0.2]

### Changed

- The install script now prompts the user to install Flatpak if it is not installed.

## [1.0.1]

### Changed

- The page published on GitHub Pages is now a styled install page instead of plain text. It has the app screenshot, a copy button on each command, and separate Install, Update and Remove sections.

## [1.0.0]

### Changed

- The repository's signing key was replaced. The app update banner and `flatpak update` cannot verify releases signed with the new key on an install made earlier. To update once, run the one-line install command again. It adds the new key.

## [0.4.0]

### Added

- A Game folders page, opened from a button on the home screen. It opens each installed game's folder, or its maps and user data in your file manager, so you can add maps or copy files. Games that are not installed are shown as such.

## [0.3.0]

### Added

- A home screen replaces the "You're all set" page: two cards for the Launcher and the Arena, a line showing which games are installed, and a Troubleshoot button. A card shows "Running" while its program is open, and a program that ends within 15 seconds gets a soft "closed after a few seconds" note.
- A Troubleshoot page, from the home screen and from the header menu on every page: the system checks (problems first, passing checks folded, with Check again), a "Can't be checked from here" section for the firewall and the graphics drivers, Copy diagnostics, Open logs folder, and Reset game environment behind a confirmation.
- A quiet system check when the window opens with the setup complete. A failed check shows a banner on the home screen with the fix one click away.
- `status` reports which games are installed (`STATUS bfme1`, `bfme2` and `rotwk`).

### Changed

- The wizard registers under the app ID Flatpak gives it, so a copy built under another ID runs beside the release app. `dev/install-local.sh` builds and installs such a copy from a checkout, and `dev/uninstall-local.sh` removes it.
- The Launcher and Arena menu entries start the app at once when the setup is complete, with no window, and open the wizard first when it is not (`bfme-installer --open launcher|arena`). Before, an unfinished setup ran silently from the menu entry for minutes.
- `reset-prefix` ends the Wine session before it deletes the prefix, so a running program is not deleted from under itself.

## [0.2.3]

### Added

- The wizard tells you when a newer release exists and can install it. A banner at the top of the window shows "Version x is available" with an Update button, and afterwards asks you to close and reopen the app. The update is installed by Flatpak's update portal from the repository the app came from, so the signature check applies, and it needs no extra permission. If the portal refuses (for example when a release asks for new permissions), the banner shows the `flatpak update` command to copy instead.

## [0.2.2]

### Changed

- The version now comes from the git tag alone. The release build stamps it into the setup script and the Flatpak metainfo, so a release no longer needs those edited by hand. The script reports `dev` when run from a checkout. The build fails early if the changelog has no section for the tag.

## [0.2.1]

### Fixed

- A setup that was stopped or killed no longer blocks the next one with "Another setup is already running". The download it had started kept running and held the setup lock. Programs the script starts, including its waiting loops, no longer inherit the lock.
- Every command that can change the setup now takes the lock, including `install` when the prefix already exists and `reset-prefix`. Before, a resumed install ran without it, so two could write the same downloads.
- The lock is released before the launcher, the Arena or a game starts. Before, a first start from a menu entry kept it for as long as the app stayed open, which blocked the wizard.
- A prefix or a launcher install that was interrupted is no longer mistaken for a finished one. Both now leave a marker until they complete, and an unfinished step is redone on the next run.
- Proton is unpacked into a temporary folder and renamed into place, so an interrupted extraction cannot leave a folder that looks complete but is missing files. A failed unpack stops with a clear message.
- A download that stalls now times out and retries (resuming where it left off) instead of hanging forever.
- Closing the wizard with "Stop and close" now ends everything the setup started, including the download and the Proton processes, not only the script.
- The "already running" message inside the Flatpak says how to clear a stuck setup (`flatpak kill`).

## [0.2.0]

### Added

- The Flatpak repository is signed. On a `v*` tag, the build imports the project key from the `FLATPAK_GPG_PRIVATE_KEY` secret and signs with the Flatpak builder action's `gpg-sign` input, then checks that a client with the project key accepts the result before anything is published.
- The public signing key (`flatpak/signing-key.gpg`) is built into the release copy of `install-flatpak.sh` and  into `bfme-installer.flatpakrepo`. The Pages site shows its fingerprint.

### Changed

- `install-flatpak.sh` verifies every download against the signing key. Running it again turns verification on for an install from an earlier release, which was added without it.
- `install-flatpak.sh` is simpler: it uses `flatpak install --or-update`, and stops with a message when the Pages repository cannot be reached.
- The Pages repository is the one the Flatpak build produces, with no separate import step.
- The release workflow uses Node 24 versions of its actions (`checkout`, `download-artifact`, `upload-artifact`, `configure-pages`, `upload-pages-artifact`, `deploy-pages` and `action-gh-release`), which removes the Node.js 20   deprecation warnings.

### Removed

- `install-flatpak.sh` no longer has `--bundle`, `--terminal`, `--repo`, `--gpg-key` or the `BFME_FLATPAK_*` environment overrides, and no longer falls back to the release bundle when the Pages repository cannot be reached. Flatpak 1.16 cannot check a bundle against a pinned key, so that fallback could not be verified. The bundle is still attached to each release and installs with `flatpak install`.

### Security

- Downloads are no longer accepted without a valid signature.

## [0.1.1] - 2026-10-05

### Fixed

- The launcher step no longer waits until you close the launcher window. The launcher's setup starts the launcher when it finishes, and Proton does not return until every program in the Wine session has ended. The script now waits for the installed launcher file, ends the Wine session, and carries on.

## [0.1.0] - 2026-10-05

### Added

- Setup script (`scripts/bfme-linux-setup.sh`) that sets up one shared Proton or Wine environment and runs the BFME All-in-One Launcher and Online Arena under it, with `doctor`, `install`, `launcher`, `arena`, `game`, `shortcuts`, `status` and `reset-prefix` commands.
- Flatpak (`com.jgbmichalski.BfmeInstaller`) on the GNOME 49 runtime, with three menu entries: BFME Installer, BFME All-in-One Launcher and BFME Online Arena.
- Setup wizard (GTK4/libadwaita) that checks the system, shows install progress, offers Retry and Resume, and shows copyable fix commands for problems only the system can fix. With no display it runs the terminal setup.
- Machine-readable status lines (`--machine`) that the wizard reads, documented in `docs/status-lines.md`.
- One-command install (`install-flatpak.sh`) that installs the 32-bit Flatpak extensions, installs the app from a Flatpak repository on GitHub Pages, falls back to the checksum-verified release bundle, and opens the wizard. Supports `--uninstall`, `--purge`, `--no-setup` and `--terminal`.
- GitHub Actions workflow that checks the scripts, tests the wizard, builds the Flatpak, and publishes the release and the Flatpak repository on `v*` tags.