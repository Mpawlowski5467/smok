import { useEffect, useState } from 'react';
import { api, type Data } from '@/lib/api';
import { Button } from '../ui/button';

/** Separate copies are made with Git. Says whether that works here, and can set it up. */
export function useGitSetup(needed: boolean) {
  const [state, setState] = useState<Data>();
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState('');
  useEffect(() => {
    if (!needed) return;
    let alive = true;
    setState(undefined);
    setIssue('');
    api('/project/git')
      .then((value) => alive && setState(value))
      .catch((error) => alive && setIssue(String(error).replace(/^Error: /, '')));
    return () => {
      alive = false;
    };
  }, [needed]);
  const initialize = async () => {
    setBusy(true);
    setIssue('');
    try {
      setState(await api('/project/git', 'POST'));
    } catch (error) {
      setIssue(String(error).replace(/^Error: /, ''));
    } finally {
      setBusy(false);
    }
  };
  return { state, busy, issue, initialize, ready: !needed || (!!state?.ready && !busy) };
}

export function GitSetup({
  git,
  quiet = false,
}: {
  git: ReturnType<typeof useGitSetup>;
  /** Say nothing once everything is ready. */
  quiet?: boolean;
}) {
  if (quiet && git.state?.ready && !git.issue) return null;
  return (
    <div role="status" className="event-banner git-setup">
      <p>{git.state?.message || (git.issue ? '' : 'Checking Git setup…')}</p>
      {git.state?.can_initialize && (
        <>
          <p>This creates local Git metadata. It does not stage, commit, or publish files.</p>
          <Button disabled={git.busy} onClick={git.initialize}>
            Initialize Git for this project
          </Button>
        </>
      )}
      {git.issue && <p role="alert">{git.issue}</p>}
    </div>
  );
}
