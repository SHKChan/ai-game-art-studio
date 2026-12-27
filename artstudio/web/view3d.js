// Small WebGL2 viewer for the studio's own .glb files (positions, normals, 16-bit linear vertex colours, 32-bit indices).
const VS = `#version 300 es
in vec3 p; in vec3 n; in vec4 c; uniform mat4 m; uniform mat3 r; out vec3 vn; out vec3 vc;
void main(){ gl_Position = m * vec4(p,1.); vn = r * n; vc = c.rgb; }`;
const FS = `#version 300 es
precision highp float; in vec3 vn; in vec3 vc; out vec4 o;
void main(){ vec3 n = normalize(vn); if(!gl_FrontFacing) n = -n; float d = max(dot(n, normalize(vec3(.4,.8,.55))), 0.); vec3 c = vc * (.55 + .75*d); o = vec4(pow(min(c,1.), vec3(1./2.2)), 1.); }`;

export async function view3d(cv, url) {
  const gl = cv.getContext('webgl2', { antialias: true, alpha: true, preserveDrawingBuffer: true });
  if (!gl) throw new Error('no WebGL');
  const res = await fetch(url);
  if (!res.ok) throw new Error('no model');
  const buf = await res.arrayBuffer(), dv = new DataView(buf), jl = dv.getUint32(12, true);
  const doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 20, jl))), bin = 20 + jl + 8;
  const part = (i) => { const v = doc.bufferViews[i]; return new Uint8Array(buf, bin + v.byteOffset, v.byteLength); };
  const prog = gl.createProgram();
  for (const [t, s] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, FS]]) { const sh = gl.createShader(t); gl.shaderSource(sh, s); gl.compileShader(sh); gl.attachShader(prog, sh); }
  gl.linkProgram(prog); if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('shader');
  gl.useProgram(prog);
  [['p', 3, gl.FLOAT, false], ['n', 3, gl.FLOAT, false], ['c', 4, gl.UNSIGNED_SHORT, true]].forEach(([name, size, type, norm], i) => { gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, part(i), gl.STATIC_DRAW); const a = gl.getAttribLocation(prog, name); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, size, type, norm, 0, 0); });
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, part(3), gl.STATIC_DRAW);
  const count = doc.accessors[3].count, { min, max } = doc.accessors[0], mid = min.map((v, i) => (v + max[i]) / 2), rad = Math.hypot(...max.map((v, i) => v - min[i])) / 2 || 1;
  gl.enable(gl.DEPTH_TEST);
  const uM = gl.getUniformLocation(prog, 'm'), uR = gl.getUniformLocation(prog, 'r');
  const st = { yaw: 0.5, pitch: 0.35, zoom: 1, spin: !matchMedia('(prefers-reduced-motion: reduce)').matches };
  const draw = () => {
    const k = Math.min(2, devicePixelRatio || 1), w = Math.round(cv.clientWidth * k) || cv.width, h = Math.round(cv.clientHeight * k) || cv.height;
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    gl.viewport(0, 0, w, h); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const cy = Math.cos(st.yaw), sy = Math.sin(st.yaw), cp = Math.cos(st.pitch), sp = Math.sin(st.pitch);
    const R = [cy, sp * sy, -cp * sy, 0, cp, sp, sy, -sp * cy, cp * cy];           // columns of Rx(pitch)·Ry(yaw)
    const s = st.zoom / (rad * 1.08), a = w / h, sx = a > 1 ? s / a : s, syy = a > 1 ? s : s * a, sz = -0.5 / (rad * 1.1);
    const t = [0, 1, 2].map(i => -(R[i] * mid[0] + R[3 + i] * mid[1] + R[6 + i] * mid[2]));
    gl.uniformMatrix3fv(uR, false, R);
    gl.uniformMatrix4fv(uM, false, [R[0] * sx, R[1] * syy, R[2] * sz, 0, R[3] * sx, R[4] * syy, R[5] * sz, 0, R[6] * sx, R[7] * syy, R[8] * sz, 0, t[0] * sx, t[1] * syy, t[2] * sz, 1]);
    gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_INT, 0);
  };
  let last = 0;
  const loop = (now) => { if (!cv.isConnected) { gl.getExtension('WEBGL_lose_context')?.loseContext(); return; } if (st.spin) { st.yaw += Math.min(60, now - last) * 0.0006; draw(); requestAnimationFrame(loop); } last = now; };
  cv.onpointerdown = (e) => { st.spin = false; cv.setPointerCapture(e.pointerId); };
  cv.onpointermove = (e) => { if (!e.buttons) return; st.yaw += e.movementX * 0.01; st.pitch = Math.max(-1.5, Math.min(1.5, st.pitch + e.movementY * 0.01)); draw(); };
  cv.onwheel = (e) => { e.preventDefault(); st.zoom = Math.max(0.4, Math.min(6, st.zoom * Math.exp(-e.deltaY * 0.001))); draw(); };
  cv.onkeydown = (e) => { const d = { ArrowLeft: [-0.15, 0], ArrowRight: [0.15, 0], ArrowUp: [0, -0.15], ArrowDown: [0, 0.15] }[e.key]; if (!d) return; e.preventDefault(); st.spin = false; st.yaw += d[0]; st.pitch += d[1]; draw(); };
  draw(); if (st.spin) requestAnimationFrame(loop);
  new ResizeObserver(draw).observe(cv);
}
