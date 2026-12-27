"""Per-game auto-switch: open a game and its profile takes over.

Watches which program is in front. The first time a profile's game comes
to the front, that profile is selected and listening starts; when the game
closes, listening stops again. Stopping by hand is respected until the
game is closed and opened again.
"""


class GameWatcher:
    def __init__(self):
        self.game = None           # exe we're currently following
        self.pid = None
        self.started = False       # did we start listening for it?
        self._again = False

    def look_again(self):
        """The list of games changed: judge the one in front once more, but remember what we started."""
        self._again = True

    @staticmethod
    def profile_for(exe, profiles, active):
        """Which profile owns this exe? The active one wins when several do."""
        if not exe:
            return None
        if exe in profiles.get(active, {}).get("apps", ()):
            return active
        for name, p in profiles.items():
            if exe in p.get("apps", ()):
                return name
        return None

    def update(self, front_pid, front_exe, profiles, active, running, alive):
        """Returns a list of actions: ("switch", profile), ("start", exe), ("stop", exe).
        `alive(pid, exe)` says whether that program is still running."""
        actions = []
        if self.game and not alive(self.pid, self.game):
            if self.started and running:
                actions.append(("stop", self.game))
                running = False
            self.game = self.pid = None
            self.started = False
        if front_exe and (self._again or (front_exe, front_pid) != (self.game, self.pid)):
            self._again = False
            name = self.profile_for(front_exe, profiles, active)
            if name is not None:
                self.game, self.pid = front_exe, front_pid
                if name != active:
                    actions.append(("switch", name))
                self.started = self.started or not running
                if not running:
                    actions.append(("start", front_exe))
        return actions
