const { ipcRenderer } = require('electron');

const layer = document.getElementById('overlay-layer');

function renderCue(payload) {
  const x = Number(payload.x ?? 0);
  const y = Number(payload.y ?? 0);
  const shape = payload.shape || 'ring';
  const label = (payload.label || '').trim();
  const durationMs = Math.max(400, Math.min(8000, Number(payload.duration_ms ?? 2200)));

  const wrapper = document.createElement('div');
  wrapper.className = 'cue';

  if (shape === 'box') {
    const w = Math.max(24, Number(payload.width ?? 120));
    const h = Math.max(20, Number(payload.height ?? 38));
    wrapper.classList.add('cue-box');
    wrapper.style.left = `${Math.round(x - w / 2)}px`;
    wrapper.style.top = `${Math.round(y - h / 2)}px`;
    wrapper.style.width = `${w}px`;
    wrapper.style.height = `${h}px`;
    if (label) {
      const tag = document.createElement('div');
      tag.className = 'cue-label';
      tag.style.left = `${Math.round(w / 2)}px`;
      tag.style.top = `${h}px`;
      tag.textContent = label;
      wrapper.appendChild(tag);
    }
  } else if (shape === 'dot') {
    wrapper.classList.add('cue-dot');
    wrapper.style.left = `${x}px`;
    wrapper.style.top = `${y}px`;
    if (label) {
      const tag = document.createElement('div');
      tag.className = 'cue-label';
      tag.style.left = '7px';
      tag.style.top = '12px';
      tag.textContent = label;
      wrapper.appendChild(tag);
    }
  } else {
    wrapper.classList.add('cue-ring');
    wrapper.style.left = `${x}px`;
    wrapper.style.top = `${y}px`;
    if (label) {
      const tag = document.createElement('div');
      tag.className = 'cue-label';
      tag.style.left = '22px';
      tag.style.top = '42px';
      tag.textContent = label;
      wrapper.appendChild(tag);
    }
  }

  layer.appendChild(wrapper);
  requestAnimationFrame(() => wrapper.classList.add('visible'));

  setTimeout(() => {
    wrapper.classList.remove('visible');
    setTimeout(() => {
      wrapper.remove();
      if (layer.children.length === 0) {
        ipcRenderer.send('overlay:idle');
      }
    }, 200);
  }, durationMs);
}

ipcRenderer.on('overlay:draw', (_event, payload) => {
  if (payload) renderCue(payload);
});

ipcRenderer.on('overlay:clear', () => {
  layer.innerHTML = '';
  ipcRenderer.send('overlay:idle');
});
