const shell = document.querySelector('.preview-shell');

function resizeArtboard() {
  shell.style.setProperty('--artboard-scale', String(shell.clientWidth / 1080));
}

new ResizeObserver(resizeArtboard).observe(shell);
resizeArtboard();

document.querySelector('.replay').addEventListener('click', () => {
  const board = document.querySelector('.artboard');
  const replacement = board.cloneNode(true);
  board.replaceWith(replacement);
});
