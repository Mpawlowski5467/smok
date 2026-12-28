import { Check, Circle, CircleAlert, CircleX, LoaderCircle } from 'lucide-react';
import { taskMark, type TaskState } from '@/lib/task-state';

/** Orange is only ever "it's your turn"; everything else has a shape of its own as well. */
export function TaskStateIcon({ state, size = 18 }: { state: TaskState; size?: number }) {
  const mark = taskMark(state);
  if (mark === 'you') return <span className="state-icon mark-you" aria-hidden="true" />;
  const Icon = { busy: LoaderCircle, good: Check, warn: CircleAlert, bad: CircleX, plain: Circle }[
    mark
  ];
  return (
    <Icon
      size={mark === 'plain' ? size - 6 : size}
      className={'state-icon mark-' + mark}
      aria-hidden="true"
    />
  );
}
