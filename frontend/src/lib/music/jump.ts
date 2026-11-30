// The player bar's song name, when the Music page already shows that
// album's songs: the page turns its drum to the song in place, with no
// navigation and so no change of level. The page sets `toSong` while it is
// mounted; it answers false when it is somewhere else, and the link goes on.
export const jump: { toSong: ((folder: string, song: string) => boolean) | null } = { toSong: null };
