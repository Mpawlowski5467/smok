# Task previews and Trash

Hover over a task in the list, focus it with the keyboard, or press its information button to see a quick preview. Press Escape to dismiss the preview. It shows short excerpts from the latest request and reply, up to three recent steps in words (such as "Changed a file" or "Running a command failed"), and how the last turn ended. The reply is shown without its Markdown marks.

Previews come from the task's local journal. Opening a preview does not ask a model to summarize the conversation or send a request to a provider. Images, provider continuation data, tool arguments, and raw tool output are excluded. These are excerpts, not a complete account of the work; open the task and its Review panel to inspect the full conversation and evidence. Each request/reply excerpt is limited to 320 characters in the API, with shorter excerpts in the hover card.

The state under a task's name is explained in the [guide](gui.md#the-task-list). It comes from the same saved records. A checked task is compared with the project's files as they are now, so its state can change without the task being opened.

Use a task's trash icon, or **… → Move to Trash** when it is open, to remove it from the list. Select **Undo** immediately afterward, or open **Trash** at the bottom of the list and choose **Restore** later. Trash survives app restarts. Restoring a task puts it back in the list without starting a model request or replaying a command.

Trash is reversible. Smok keeps the journal, messages, checkpoints, branch workspace, and related local files. It does not undo edits made by that task. Moving the open task to Trash opens another available one, or creates an empty one if needed.

Stop a task's active turn, pending approval, and background processes before moving it to Trash. A task open in another Smok process must be closed there first. A rejected operation leaves its ownership and pending approvals intact.

Trash is a workspace UI setting stored in `.smok/gui-session-trash.json`; it is not permanent deletion or secure erasure. The underlying CLI journal remains on disk. **… → Continue in the terminal** still releases a task without moving it to Trash.
