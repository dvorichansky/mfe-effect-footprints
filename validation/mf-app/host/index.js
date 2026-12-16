// Host shell: writes its own globals/keys, then mounts both remotes.
window.hostState = { user: 'guest' };                       // G: host only
localStorage.setItem('host:lang', 'uk');                      // S: host only
import('./bootstrap');
