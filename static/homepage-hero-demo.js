(function () {
    'use strict';
    var wrap = document.querySelector('.current-hero-wrap');
    var toggle = document.querySelector('.current-animation-toggle');
    var replay = document.querySelector('.current-animation-replay');
    if (!wrap) return;

    if (toggle) {
        toggle.addEventListener('click', function () {
            var paused = wrap.classList.toggle('is-paused');
            toggle.setAttribute('aria-pressed', String(paused));
            toggle.textContent = paused ? 'Play animation' : 'Pause animation';
        });
    }
    if (replay) {
        replay.addEventListener('click', function () {
            wrap.classList.remove('is-paused');
            if (toggle) {
                toggle.setAttribute('aria-pressed', 'false');
                toggle.textContent = 'Pause animation';
            }
            wrap.classList.add('is-restarting');
            window.requestAnimationFrame(function () {
                window.requestAnimationFrame(function () {
                    wrap.classList.remove('is-restarting');
                });
            });
        });
    }
}());
