import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type VerificationReport } from '@/lib/api';

/**
 * The latest receipt, compared with the files as they are now. It is read again when a
 * turn ends, when checkpoints change and when the window regains focus, because the files
 * may have been edited elsewhere in between.
 */
export function useVerification(id: string, busy: boolean, checkpoints: string) {
  const [report, setReport] = useState<VerificationReport>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const request = useRef(0);
  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    setLoading(true);
    setError('');
    try {
      const value = await api<VerificationReport>(`/sessions/${id}/verification`);
      if (request.current === sequence) setReport(value);
    } catch (error) {
      if (request.current === sequence) setError(String(error).replace(/^Error: /, ''));
    } finally {
      if (request.current === sequence) setLoading(false);
    }
  }, [id]);
  useEffect(() => {
    if (busy) {
      // The next answer is about this turn; never show the last one's as if it were.
      setReport(undefined);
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
  return { report, error, loading, refresh };
}
