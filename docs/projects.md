# Projects and the welcome screen

Open the Smok desktop app without `--workspace` to see the welcome screen. It offers recent projects, opening an existing folder, and a short creation guide. The native folder chooser opens only when you choose a folder; startup does not show it automatically.

Create a project by choosing its name and parent folder, then describing its goal and, optionally, its audience, project type, and preferred stack. Smok creates a new folder containing `PROJECT.md`, a plain-language brief and suggested first steps. This does not call a model, install dependencies, initialize Git, or overwrite an existing folder. Start a conversation in the new project when you are ready to implement it. If the folder is created but cannot open, use **Retry open**; the brief remains on disk.

## Work with several projects

Smok keeps projects in one desktop window. Click the project button above **New session** to open a pop-up with recent projects, **Open folder**, and **Create a project**. The creation questionnaire stays inside this pop-up. Closing it returns to the chat; choosing another project switches the same window.

Each desktop project keeps its own local server, conversations, tools, workspace root, and retained view. Switching back restores its selected chat, draft, and interface state. Active work in other projects continues in the background. Opening the same canonical folder reuses it. **Projects** in the menu-bar menu opens the pop-up in the active workspace. Closing the desktop window hides it and keeps work running; **Quit Smok** stops every project server and allows active tasks to clean up.

For browser use, run `smok-gui` without `--workspace` to open the same welcome screen. Enter folder paths directly; the native folder chooser is available in the desktop app. Switching projects uses the current tab and reuses its existing local servers. The selected chat and unsent drafts are saved in tab storage for returning to that project. If the browser cannot store a draft, Smok keeps the current page and reports the problem before switching. The launcher owns the servers and stops them when it exits; closing the browser tab alone does not stop its server. Each server uses its own loopback origin and authentication cookie. A launch link contains a temporary access token, so keep it private.

`smok-gui --workspace /path/to/project` opens that project directly. The existing `smok --gui` command continues to open the current directory, or the directory passed with `-C`/`--workspace`.

## Recent projects

The recent-project registry is stored outside project repositories:

- macOS: `~/Library/Application Support/Smok/projects.json`
- Linux: `$XDG_DATA_HOME/smok/projects.json`, or `~/.local/share/smok/projects.json`
- Windows: `%LOCALAPPDATA%\Smok\projects.json`

It stores folder paths, names, last-opened times, and optional creation-brief fields. It does not store model credentials or conversation content. Removing a recent entry removes only that entry; it never deletes the project folder or its conversations. Missing folders remain recognizable as unavailable entries. Registry updates use a file lock and atomic replacement so concurrently open projects preserve each other's entries. If the registry is unreadable, Smok preserves it and still permits opening or creating a project.

Tests and managed deployments can set `SMOK_PROJECTS_DATA` to a separate directory for this registry. This variable changes the app's registry location, not any project workspace.
