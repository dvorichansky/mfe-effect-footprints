Promise.all([import('remote1/widget'), import('remote2/widget')]).then(([w1, w2]) => {
  w1.mount(document.getElementById('slot-1'));
  w2.mount(document.getElementById('slot-2'));
});
