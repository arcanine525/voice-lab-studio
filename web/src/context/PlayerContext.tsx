import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { DockTrack } from "../lib/types";

interface StudioDraft {
  text: string;
  voiceId?: string | null;
  temperature?: number;
  sampleRate?: number;
}

interface PlayerContextValue {
  track: DockTrack | null;
  playTrack: (track: DockTrack) => void;
  closePlayer: () => void;
  draft: StudioDraft | null;
  setDraft: (draft: StudioDraft | null) => void;
}

const PlayerContext = createContext<PlayerContextValue | null>(null);

export function PlayerProvider({ children }: { children: ReactNode }) {
  const [track, setTrack] = useState<DockTrack | null>(null);
  const [draft, setDraft] = useState<StudioDraft | null>(null);

  const playTrack = useCallback((next: DockTrack) => {
    setTrack({ ...next, id: `${next.id}-${Date.now()}` });
  }, []);

  const closePlayer = useCallback(() => setTrack(null), []);

  return (
    <PlayerContext.Provider value={{ track, playTrack, closePlayer, draft, setDraft }}>
      {children}
    </PlayerContext.Provider>
  );
}

export function usePlayer(): PlayerContextValue {
  const ctx = useContext(PlayerContext);
  if (!ctx) throw new Error("usePlayer must be used inside PlayerProvider");
  return ctx;
}
