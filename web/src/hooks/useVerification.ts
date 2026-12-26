import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, type VerificationReport } from '@/lib/api';

/**
 * The latest receipt, compared with the files as they are now. Without an ID nothing is
 * read. It is read again when a
 * turn ends, when checkpoints change and when the window regains focus, because the files
 * may have been edited elsewhere in between.
 */
export function useVerification(id: string, busy: boolean, checkpoints: string) {
  // Kept with its task, so that another one never shows it.
  const [answer, setAnswer] = useState<{
    id: string;
    report?: VerificationReport;
    error?: string;
  }>();
  const [loading, setLoading] = useState(false);
  const request = useRef(0);
  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    setLoading(true);
    setAnswer((last) => last && { ...last, error: undefined });
    try {
      const report = await api<VerificationReport>(`/sessions/${id}/verification`);
      if (request.current === sequence) setAnswer({ id, report });
    } catch (error) {
      if (request.current === sequence)
        setAnswer((last) => ({
          ...(last?.id === id ? last : { id }),
          error: String(error).replace(/^Error: /, ''),
        }));
    } finally {
      if (request.current === sequence) setLoading(false);
    }
  }, [id]);
  useEffect(() => {
    if (busy) {
      // The next answer is about this turn; never show the last one's as if it were.
      setAnswer(undefined);
      return;
    }
    if (!id) return;
    void refresh();
    const again = () => void refresh();
    window.addEventListener('focus', again);
    return () => {
      window.removeEventListener('focus', again);
      request.current += 1;
      setLoading(false);
    };
  }, [id, busy, checkpoints, refresh]);
  const { report, error = '' } = answer?.id === id ? answer : {};
  return useMemo(() => ({ report, error, loading, refresh }), [report, error, loading, refresh]);
}
export type Verification = ReturnType<typeof useVerification>;
