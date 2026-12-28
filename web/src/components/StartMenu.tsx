import {
  AtSign,
  Columns2,
  FlaskConical,
  ImagePlus,
  MessagesSquare,
  Mic,
  Plus,
  Send,
} from 'lucide-react';
import { Menu } from './Menu';
import type { WorkPageName } from './work/WorkPage';

/** The + beside the message: what to add to it, and the bigger ways to get something done. */
export function StartMenu({
  disabled,
  writable,
  vision,
  onImage,
  onMention,
  onVoice,
  onOpen,
}: {
  disabled: boolean;
  /** The message can be typed in now. */
  writable: boolean;
  vision: boolean;
  onImage: () => void;
  onMention: () => void;
  onVoice: () => void;
  onOpen: (page: WorkPageName) => void;
}) {
  return (
    <Menu
      className="start-menu"
      label="More ways to start"
      icon={<Plus size={18} />}
      disabled={disabled}
      items={[
        {
          id: 'image',
          icon: <ImagePlus size={18} />,
          title: 'Add an image',
          note: vision ? 'Or drag it onto your message' : 'For models that can see. This one can’t',
          disabled: !writable,
          run: onImage,
        },
        {
          id: 'mention',
          icon: <AtSign size={18} />,
          title: 'Mention a file',
          note: 'Or type @ in your message',
          disabled: !writable,
          run: onMention,
        },
        {
          id: 'voice',
          icon: <Mic size={18} />,
          title: 'Dictate',
          note: 'Speak your message, then read it before you send it',
          disabled: !writable,
          run: onVoice,
        },
        {
          id: 'compare',
          icon: <Columns2 size={18} />,
          title: 'Compare two models',
          note: 'Both try it in separate copies; you pick one',
          run: () => onOpen('compare'),
        },
        {
          id: 'opinion',
          icon: <MessagesSquare size={18} />,
          title: 'Get a second opinion',
          note: 'Ask another model without changing files',
          run: () => onOpen('opinion'),
        },
        {
          id: 'experiment',
          icon: <FlaskConical size={18} />,
          title: 'Run an experiment',
          note: 'Test two explanations, or undo just one part',
          run: () => onOpen('experiment'),
        },
        {
          id: 'handoff',
          icon: <Send size={18} />,
          title: 'Hand off',
          note: 'Continue in Codex or Claude Code',
          run: () => onOpen('handoff'),
        },
      ]}
    />
  );
}
