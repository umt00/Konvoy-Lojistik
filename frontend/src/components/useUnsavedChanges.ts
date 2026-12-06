import { useCallback, useEffect, useRef } from "react";
import { useBeforeUnload, useBlocker } from "react-router-dom";

export function useUnsavedChanges(dirty: boolean) {
  const saved = useRef(false);
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    dirty && !saved.current && currentLocation.pathname !== nextLocation.pathname,
  );

  useEffect(() => {
    if (blocker.state !== "blocked") return;
    if (window.confirm("Kaydedilmemiş değişiklikler var. Bu sayfadan ayrılmak istiyor musunuz?")) blocker.proceed();
    else blocker.reset();
  }, [blocker]);

  useBeforeUnload(useCallback(event => {
    if (dirty && !saved.current) {
      event.preventDefault();
      event.returnValue = "";
    }
  }, [dirty]));

  return () => { saved.current = true; };
}
