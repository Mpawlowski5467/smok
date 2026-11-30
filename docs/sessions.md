# Chat previews and Trash

Hover over a chat in the sidebar, focus it with the keyboard, or press its information button to see a quick preview. Press Escape to dismiss the preview. It shows short excerpts from the latest request and reply, up to three recent tool outcomes, and the recorded turn status.

Previews come from the chat's local journal. Opening a preview does not ask a model to summarize the conversation or send a request to a provider. Images, provider continuation data, tool arguments, and raw tool output are excluded. These are excerpts, not a complete account of the work; open the chat and its verification panel to inspect the full conversation and evidence. Each request/reply excerpt is limited to 320 characters in the API, with shorter excerpts in the hover card.

Use a chat's trash icon to remove it from the sidebar. Select **Undo** immediately afterward, or open **Trash** beside the chat list and choose **Restore** later. Trash survives app restarts. Restoring a chat puts it back in the list without starting a model request or replaying a command.

Trash is reversible. Smok keeps the journal, messages, checkpoints, branch workspace, and related local files. It does not undo edits made by that chat. Moving a selected chat to Trash opens another available chat, or creates an empty one if needed.

Stop a chat's active turn, pending approval, and background processes before moving it to Trash. A chat open in another Smok process must be closed there first. A rejected operation leaves its ownership and pending approvals intact.

Trash is a workspace UI setting stored in `.smok/gui-session-trash.json`; it is not permanent deletion or secure erasure. The underlying CLI journal remains on disk. Existing release/disconnect controls still release ownership without moving a chat to Trash.
