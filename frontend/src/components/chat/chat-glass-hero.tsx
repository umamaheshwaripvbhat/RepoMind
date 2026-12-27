"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

interface ChatGlassHeroProps {
  repoName?: string | null;
  onStartAsking: () => void;
}

const FIVE_TERMS = [
  {
    term: "AST Chunking",
    body: "Tree-sitter parses Python, JavaScript, and TypeScript into whole functions, classes, and methods so retrieval never splits logic mid-statement.",
  },
  {
    term: "Hybrid RRF",
    body: "Dense 384-dim pgvector cosine similarity and atomically versioned bm25s lexical scores are fused via Reciprocal Rank Fusion.",
  },
  {
    term: "Cross-Encoder",
    body: "A MiniLM reranker scores candidate query–code pairs jointly, pushing exact implementations ahead of loosely related matches.",
  },
  {
    term: "Graph Context",
    body: "NetworkX dependency traversal expands top hits with callers, callees, and imports labeled honestly as static_verified or inferred.",
  },
  {
    term: "Grounded Citations",
    body: "Every claim streams over SSE with clickable [E1] citations verified against exact file paths, line ranges, and commit SHAs.",
  },
];

type Vec2 = [number, number];

interface CellSpec {
  id: string;
  getPoints: (pts: Record<string, Vec2>) => Vec2[];
}

const CELL_SPECS: CellSpec[] = [
  { id: "A", getPoints: (p) => [p.TL, p.tAB, p.J0, p.bAD, p.BL] },
  { id: "B", getPoints: (p) => [p.tAB, p.tBC, p.J1, p.J0] },
  { id: "C", getPoints: (p) => [p.tBC, p.tCE, p.J2, p.J1] },
  { id: "D", getPoints: (p) => [p.J0, p.J1, p.J2, p.bDE, p.bAD] },
  { id: "E", getPoints: (p) => [p.tCE, p.TR, p.BR, p.bDE, p.J2] },
];

function insetPolygon(poly: Vec2[], inset: number): Vec2[] {
  const n = poly.length;
  if (n < 3) return poly;
  // Compute centroid for robust inward normal orientation
  let cx = 0;
  let cy = 0;
  for (const [x, y] of poly) {
    cx += x;
    cy += y;
  }
  cx /= n;
  cy /= n;

  // Offset each edge inward and intersect adjacent offset lines
  const lines: Array<{ p: Vec2; d: Vec2 }> = [];
  for (let i = 0; i < n; i++) {
    const a = poly[i];
    const b = poly[(i + 1) % n];
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const len = Math.hypot(dx, dy) || 1;
    let nx = -dy / len;
    let ny = dx / len;
    const mx = (a[0] + b[0]) * 0.5;
    const my = (a[1] + b[1]) * 0.5;
    if ((cx - mx) * nx + (cy - my) * ny < 0) {
      nx = -nx;
      ny = -ny;
    }
    lines.push({
      p: [a[0] + nx * inset, a[1] + ny * inset],
      d: [dx, dy],
    });
  }

  const out: Vec2[] = [];
  for (let i = 0; i < n; i++) {
    const l1 = lines[(i + n - 1) % n];
    const l2 = lines[i];
    const denom = l1.d[0] * l2.d[1] - l1.d[1] * l2.d[0];
    if (Math.abs(denom) < 1e-5) {
      out.push(l2.p);
    } else {
      const rx = l2.p[0] - l1.p[0];
      const ry = l2.p[1] - l1.p[1];
      const t = (rx * l2.d[1] - ry * l2.d[0]) / denom;
      out.push([l1.p[0] + l1.d[0] * t, l1.p[1] + l1.d[1] * t]);
    }
  }
  return out;
}

function buildRoundedShape(pts: Vec2[], radius: number): THREE.Shape {
  const shape = new THREE.Shape();
  const n = pts.length;
  if (n < 3) return shape;

  for (let i = 0; i < n; i++) {
    const prev = pts[(i + n - 1) % n];
    const curr = pts[i];
    const next = pts[(i + 1) % n];
    const v1x = prev[0] - curr[0];
    const v1y = prev[1] - curr[1];
    const v2x = next[0] - curr[0];
    const v2y = next[1] - curr[1];
    const len1 = Math.hypot(v1x, v1y) || 1;
    const len2 = Math.hypot(v2x, v2y) || 1;
    const r = Math.min(radius, len1 * 0.35, len2 * 0.35);

    const startX = curr[0] + (v1x / len1) * r;
    const startY = curr[1] + (v1y / len1) * r;
    const endX = curr[0] + (v2x / len2) * r;
    const endY = curr[1] + (v2y / len2) * r;

    if (i === 0) {
      shape.moveTo(startX, startY);
    } else {
      shape.lineTo(startX, startY);
    }
    shape.quadraticCurveTo(curr[0], curr[1], endX, endY);
  }
  shape.closePath();
  return shape;
}

function drawPanelTexture(
  width: number,
  height: number,
  ctaHovered: boolean,
  linkHovered: boolean
): HTMLCanvasElement {
  const dpr = Math.min(Math.max(window.devicePixelRatio || 1.5, 1.5), 2);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(2, Math.round(width * dpr));
  canvas.height = Math.max(2, Math.round(height * dpr));
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas;

  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);

  const S = width / 1100;
  const padX = Math.max(28, width * 0.065);

  // Eyebrow
  ctx.font = `500 ${Math.max(9.5, 11 * S)}px "IBM Plex Mono", monospace`;
  ctx.fillStyle = "rgba(255, 255, 255, 0.42)";
  const eyebrow = "GROUNDED CODEBASE INTELLIGENCE";
  ctx.fillText(eyebrow, padX, height * 0.16);

  // 2-line gradient headline: "Reason / in glass."
  const headSize = Math.min(width * 0.088, height * 0.22, 84);
  const headY = height * 0.25 + headSize * 0.85;
  const grad = ctx.createLinearGradient(0, headY - headSize, 0, headY + headSize);
  grad.addColorStop(0, "#e4e4e8");
  grad.addColorStop(1, "#b4b4bc");
  ctx.fillStyle = grad;
  ctx.font = `500 ${headSize}px "IBM Plex Sans", system-ui, sans-serif`;
  ctx.fillText("Reason", padX, headY);
  ctx.fillText("in glass.", padX, headY + headSize * 0.98);

  // Two-line subhead
  const subSize = Math.max(12, Math.min(16 * S, 16));
  const subY = headY + headSize * 0.98 + Math.max(24, height * 0.08);
  ctx.font = `400 ${subSize}px "IBM Plex Sans", system-ui, sans-serif`;
  ctx.fillStyle = "rgba(255, 255, 255, 0.58)";
  ctx.fillText(
    "Hybrid pgvector + bm25s retrieval, NetworkX graph expansion,",
    padX,
    subY
  );
  ctx.fillText(
    "and verified [E1] source citations in real time.",
    padX,
    subY + subSize * 1.48
  );

  // "Start asking" light pill (turns #36d67e green on hover)
  const btnW = Math.max(114, 126 * S);
  const btnH = Math.max(34, 40 * S);
  const btnY = subY + subSize * 2.55;
  ctx.fillStyle = ctaHovered ? "#36d67e" : "#f1f1f4";
  ctx.beginPath();
  ctx.roundRect(padX, btnY, btnW, btnH, 6);
  ctx.fill();

  ctx.fillStyle = "#0a0a0c";
  ctx.font = `600 ${Math.max(12, 13 * S)}px "IBM Plex Sans", system-ui, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("Start asking", padX + btnW / 2, btnY + btnH / 2 + 0.5);

  // "How RAG works ->" link
  ctx.textAlign = "left";
  ctx.fillStyle = linkHovered ? "#ffffff" : "rgba(255, 255, 255, 0.78)";
  ctx.font = `500 ${Math.max(12, 13 * S)}px "IBM Plex Sans", system-ui, sans-serif`;
  const linkX = padX + btnW + Math.max(18, 22 * S);
  const linkLabel = "How RAG works →";
  ctx.fillText(linkLabel, linkX, btnY + btnH / 2 + 0.5);
  if (linkHovered) {
    const tw = ctx.measureText(linkLabel).width;
    ctx.fillRect(linkX, btnY + btnH / 2 + 8, tw, 1);
  }

  // Bottom metadata
  ctx.textBaseline = "alphabetic";
  ctx.font = `400 ${Math.max(9.5, 11 * S)}px "IBM Plex Mono", monospace`;
  ctx.fillStyle = "rgba(255, 255, 255, 0.34)";
  ctx.fillText("RepoMind AI", padX, height - Math.max(16, height * 0.055));
  ctx.textAlign = "right";
  ctx.fillText(
    "pgvector · bm25s · NetworkX",
    width - padX,
    height - Math.max(16, height * 0.055)
  );

  return canvas;
}

function drawNavTexture(
  width: number,
  height: number,
  repoName: string
): HTMLCanvasElement {
  const dpr = Math.min(Math.max(window.devicePixelRatio || 1.5, 1.5), 2);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(2, Math.round(width * dpr));
  canvas.height = Math.max(2, Math.round(height * dpr));
  const ctx = canvas.getContext("2d");
  if (!ctx) return canvas;

  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);

  const padX = Math.max(20, width * 0.03);
  const midY = height / 2;

  // Square mark + RepoMind
  ctx.fillStyle = "#e8e8ec";
  ctx.beginPath();
  ctx.roundRect(padX, midY - 7, 14, 14, 3);
  ctx.fill();

  ctx.fillStyle = "#ffffff";
  ctx.font = `600 ${Math.max(12, Math.min(14, height * 0.34))}px "IBM Plex Sans", system-ui, sans-serif`;
  ctx.textBaseline = "middle";
  ctx.fillText("RepoMind", padX + 22, midY + 0.5);

  // Center subtle indicators
  ctx.fillStyle = "rgba(255, 255, 255, 0.55)";
  ctx.textAlign = "center";
  ctx.font = `400 ${Math.max(10.5, Math.min(12, height * 0.28))}px "IBM Plex Mono", monospace`;
  ctx.fillText("Hybrid RAG  ·  Graph Context  ·  Citations", width / 2, midY + 0.5);

  // Right active repo badge
  ctx.textAlign = "right";
  ctx.fillStyle = "rgba(255, 255, 255, 0.72)";
  const trimmedRepo =
    repoName.length > 22 ? `${repoName.slice(0, 21)}…` : repoName;
  ctx.fillText(trimmedRepo, width - padX, midY + 0.5);

  return canvas;
}

function easeInCubic(t: number): number {
  return t * t * t;
}

function easeOutBack(t: number): number {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}

export function ChatGlassHero({ repoName, onStartAsking }: ChatGlassHeroProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [shattered, setShattered] = useState(false);
  const [webglReady, setWebglReady] = useState(true);
  const [ctaHovered, setCtaHovered] = useState(false);
  const [linkHovered, setLinkHovered] = useState(false);
  const [backHovered, setBackHovered] = useState(false);

  const shatteredRef = useRef(false);
  const ctaHoveredRef = useRef(false);
  const linkHoveredRef = useRef(false);
  const redrawPanelRef = useRef<(() => void) | null>(null);
  const triggerTransitionRef = useRef<((toShattered: boolean) => void) | null>(
    null
  );

  useEffect(() => {
    ctaHoveredRef.current = ctaHovered;
    redrawPanelRef.current?.();
  }, [ctaHovered]);

  useEffect(() => {
    linkHoveredRef.current = linkHovered;
    redrawPanelRef.current?.();
  }, [linkHovered]);

  const handleToggleShatter = useCallback((next: boolean) => {
    shatteredRef.current = next;
    setShattered(next);
    triggerTransitionRef.current?.(next);
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    if (
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      setWebglReady(false);
      return;
    }

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: false,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglReady(false);
      return;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    container.innerHTML = "";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x050507);

    const pmrem = new THREE.PMREMGenerator(renderer);
    const envTex = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = envTex;
    scene.environmentIntensity = 0.42;

    const keyLight = new THREE.DirectionalLight(0xeef4ff, 1.35);
    keyLight.position.set(-420, 480, 720);
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0xa78bfa, 0.45);
    rimLight.position.set(420, -240, 380);
    scene.add(rimLight);

    const camera = new THREE.PerspectiveCamera(30, 1, 10, 6000);

    // Cursor glow shader uniforms shared across glass pieces
    const glowUniforms = {
      uCursorWorld: { value: new THREE.Vector3(0, 0, 0) },
      uHoverAlpha: { value: 0 },
      uScale: { value: 1 },
    };

    const createGlassMaterial = (withGlow: boolean, baseIridescence = 0.55) => {
      const mat = new THREE.MeshPhysicalMaterial({
        color: 0x17171b,
        roughness: 0.36,
        metalness: 0.06,
        clearcoat: 0.7,
        clearcoatRoughness: 0.12,
        specularIntensity: 0.7,
        iridescence: baseIridescence,
        iridescenceIOR: 1.3,
        iridescenceThicknessRange: [250, 650],
        envMapIntensity: 1.0,
      });

      if (withGlow) {
        mat.onBeforeCompile = (shader) => {
          shader.uniforms.uCursorWorld = glowUniforms.uCursorWorld;
          shader.uniforms.uHoverAlpha = glowUniforms.uHoverAlpha;
          shader.uniforms.uScale = glowUniforms.uScale;
          shader.vertexShader = shader.vertexShader
            .replace(
              "#include <common>",
              `#include <common>
               varying vec3 vFacetWorldPos;`
            )
            .replace(
              "#include <worldpos_vertex>",
              `#include <worldpos_vertex>
               vFacetWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;`
            );
          shader.fragmentShader = shader.fragmentShader
            .replace(
              "#include <common>",
              `#include <common>
               uniform vec3 uCursorWorld;
               uniform float uHoverAlpha;
               uniform float uScale;
               varying vec3 vFacetWorldPos;`
            )
            .replace(
              "#include <emissivemap_fragment>",
              `#include <emissivemap_fragment>
               float facetDist = distance(vFacetWorldPos.xy, uCursorWorld.xy);
               float facetRadius = max(120.0, 300.0 * uScale);
               float facetGlow = exp(-1.6 * pow(facetDist / facetRadius, 2.0));
               totalEmissiveRadiance += vec3(0.42, 0.37, 0.62) * 0.16 * facetGlow * uHoverAlpha;`
            );
        };
      }
      return mat;
    };

    const rootGroup = new THREE.Group();
    scene.add(rootGroup);

    // 5 panel shards + 1 nav slab
    interface PieceState {
      id: string;
      isNav: boolean;
      group: THREE.Group;
      glassMesh: THREE.Mesh;
      faceMesh: THREE.Mesh;
      material: THREE.MeshPhysicalMaterial;
      zSpring: number;
      zVel: number;
      rxSpring: number;
      rxVel: number;
      rySpring: number;
      ryVel: number;
      shatterDir: THREE.Vector3;
      shatterAxis: THREE.Vector3;
      shatterSpin: number;
      stagger: number;
    }

    const panelTex = new THREE.CanvasTexture(document.createElement("canvas"));
    panelTex.colorSpace = THREE.SRGBColorSpace;
    const navTex = new THREE.CanvasTexture(document.createElement("canvas"));
    navTex.colorSpace = THREE.SRGBColorSpace;

    const panelFaceMat = new THREE.MeshBasicMaterial({
      map: panelTex,
      transparent: true,
      depthWrite: false,
    });
    const navFaceMat = new THREE.MeshBasicMaterial({
      map: navTex,
      transparent: true,
      depthWrite: false,
    });

    const pieces: PieceState[] = [];
    const allIds = ["NAV", ...CELL_SPECS.map((c) => c.id)];

    allIds.forEach((id, idx) => {
      const isNav = id === "NAV";
      const group = new THREE.Group();
      const material = createGlassMaterial(true, 0.55);
      const glassMesh = new THREE.Mesh(new THREE.BufferGeometry(), material);
      glassMesh.userData.pieceId = id;
      const faceMesh = new THREE.Mesh(
        new THREE.BufferGeometry(),
        isNav ? navFaceMat : panelFaceMat
      );
      group.add(glassMesh);
      group.add(faceMesh);
      rootGroup.add(group);

      const angle = (idx / allIds.length) * Math.PI * 2 + 0.4;
      pieces.push({
        id,
        isNav,
        group,
        glassMesh,
        faceMesh,
        material,
        zSpring: 0,
        zVel: 0,
        rxSpring: 0,
        rxVel: 0,
        rySpring: 0,
        ryVel: 0,
        shatterDir: new THREE.Vector3(
          Math.cos(angle) * (240 + (idx % 3) * 90),
          Math.sin(angle) * 140 - 190,
          440 + (idx % 4) * 95
        ),
        shatterAxis: new THREE.Vector3(
          Math.sin(idx * 1.7 + 0.5),
          Math.cos(idx * 2.1 + 0.3),
          Math.sin(idx * 0.9 - 0.4)
        ).normalize(),
        shatterSpin: 2.0 + (idx % 4) * 0.42,
        stagger: isNav ? 0 : idx * 0.03,
      });
    });

    // Floating 3D smoked-glass "<- Back" sliver shard (visible only in shattered view)
    const backSliverMat = createGlassMaterial(false, 0.35);
    const backSliverMesh = new THREE.Mesh(new THREE.BufferGeometry(), backSliverMat);
    backSliverMesh.scale.setScalar(0.001);
    backSliverMesh.visible = false;
    scene.add(backSliverMesh);

    let width = container.clientWidth || 720;
    let height = container.clientHeight || 420;
    let blockW = width * 0.9;
    let blockH = height * 0.86;
    let navH = blockH * 0.115;
    let gapPx = 12;
    let panelH = blockH - navH - gapPx;
    let S = blockW / 1730;
    let panelTopY = blockH / 2 - navH - gapPx;
    let navCenterY = blockH / 2 - navH / 2;

    const redrawTextures = () => {
      const pCanvas = drawPanelTexture(
        blockW,
        panelH,
        ctaHoveredRef.current,
        linkHoveredRef.current
      );
      panelTex.image = pCanvas;
      panelTex.needsUpdate = true;

      const nCanvas = drawNavTexture(blockW, navH, repoName || "AI Studio");
      navTex.image = nCanvas;
      navTex.needsUpdate = true;
    };
    redrawPanelRef.current = redrawTextures;

    const rebuildBackSliver = () => {
      const k = width / 1918;
      const pts: Vec2[] = [
        [(-0.5 + 0.147) * width, (0.5 - 0.243) * height],
        [(-0.5 + 0.252) * width, (0.5 - 0.169) * height],
        [(-0.5 + 0.287) * width, (0.5 - 0.277) * height],
        [(-0.5 + 0.151) * width, (0.5 - 0.258) * height],
      ];
      let cx = 0;
      let cy = 0;
      for (const [x, y] of pts) {
        cx += x;
        cy += y;
      }
      cx /= pts.length;
      cy /= pts.length;
      const localPts: Vec2[] = pts.map(([x, y]) => [x - cx, y - cy]);
      const shape = buildRoundedShape(localPts, Math.max(6, 14 * k));
      backSliverMesh.geometry.dispose();
      backSliverMesh.geometry = new THREE.ExtrudeGeometry(shape, {
        depth: Math.max(5, 11 * k),
        bevelEnabled: true,
        bevelThickness: Math.max(1.2, 2.2 * k),
        bevelSize: Math.max(1.2, 2.2 * k),
        bevelSegments: 3,
      });
      backSliverMesh.position.set(cx, cy, 24);
    };

    const handleResize = () => {
      width = Math.max(280, container.clientWidth);
      height = Math.max(300, container.clientHeight);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      const dist = height / (2 * Math.tan(THREE.MathUtils.degToRad(15)));
      camera.position.set(0, 0, dist);
      camera.updateProjectionMatrix();

      const sideMargin = width < 540 ? 12 : width * 0.045;
      const vertMargin = width < 540 ? 12 : height * 0.06;
      blockW = Math.max(240, width - sideMargin * 2);
      blockH = Math.max(240, height - vertMargin * 2);
      navH = Math.max(34, blockH * 0.115);
      gapPx = Math.max(8, 12 * (blockW / 900));
      panelH = Math.max(180, blockH - navH - gapPx);
      S = Math.max(0.35, blockW / 1730);
      glowUniforms.uScale.value = S;
      panelTopY = blockH / 2 - navH - gapPx;
      navCenterY = blockH / 2 - navH / 2;

      redrawTextures();
      rebuildBackSliver();
    };

    handleResize();
    const ro = new ResizeObserver(handleResize);
    ro.observe(container);

    // Pointer tracking
    const pointerNdc = new THREE.Vector2(0, 0);
    let pointerInside = false;
    const pointerPanelNorm = { x: 0.5, y: 0.5 };
    const raycaster = new THREE.Raycaster();
    let hoveredPieceId: string | null = null;

    const onPointerMove = (e: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = -(((e.clientY - rect.top) / rect.height) * 2 - 1);
      pointerNdc.set(nx, ny);
      pointerInside = true;
      pointerPanelNorm.x = (e.clientX - rect.left) / rect.width;
      pointerPanelNorm.y = (e.clientY - rect.top) / rect.height;
      glowUniforms.uCursorWorld.value.set(
        (nx * width) / 2,
        (ny * height) / 2,
        0
      );
    };
    const onPointerLeave = () => {
      pointerInside = false;
      hoveredPieceId = null;
    };

    renderer.domElement.addEventListener("pointermove", onPointerMove);
    renderer.domElement.addEventListener("pointerleave", onPointerLeave);

    // Transition state (load fly-in + shatter / reassemble)
    let transitionMode: "flyIn" | "idle" | "shatter" | "shattered" | "reassemble" =
      "flyIn";
    let transitionStart = performance.now() / 1000;

    triggerTransitionRef.current = (toShattered: boolean) => {
      transitionMode = toShattered ? "shatter" : "reassemble";
      transitionStart = performance.now() / 1000;
    };

    const rebuildGeometry = (timeSec: number) => {
      const portrait = height > width * 1.05;
      const drift = (amp: number, period: number, phase: number) =>
        Math.sin((timeSec * Math.PI * 2) / period + phase) * amp;

      const push = (px: number, py: number, lockY: boolean): Vec2 => {
        if (!pointerInside || shatteredRef.current) return [px, py];
        const dx = px - pointerPanelNorm.x;
        const dy = py - pointerPanelNorm.y;
        const d = Math.hypot(dx, dy);
        if (d < 0.6 && d > 1e-4) {
          const f = ((0.6 - d) / 0.6) * 0.045;
          return [
            THREE.MathUtils.clamp(px + (dx / d) * f, 0.1, 0.9),
            lockY ? py : THREE.MathUtils.clamp(py + (dy / d) * f, 0.15, 0.88),
          ];
        }
        return [px, py];
      };

      const tAB = push(0.22 + drift(0.025, 13, 0.2), 0, true);
      const tBC = push(0.515 + drift(0.028, 16, 1.4), 0, true);
      const tCE = push(0.84 + drift(0.022, 11, 2.5), 0, true);
      const bAD = push(0.34 + drift(0.026, 14, 0.9), 1, true);
      const bDE = push(0.865 + drift(0.02, 18, 3.1), 1, true);
      const J0 = push(0.385 + drift(0.026, 15, 0.4), 0.72 + drift(0.04, 17, 1.1), false);
      const J1 = push(0.48 + drift(0.028, 12, 2.1), 0.62 + drift(0.042, 19, 0.6), false);
      const J2 = push(0.716 + drift(0.024, 14, 3.4), 0.49 + drift(0.038, 13, 2.7), false);

      const mapPt = ([nx, ny]: Vec2): Vec2 => {
        const ux = portrait ? ny : nx;
        const uy = portrait ? nx : ny;
        return [-blockW / 2 + ux * blockW, panelTopY - uy * panelH];
      };

      const pts: Record<string, Vec2> = {
        TL: mapPt([0, 0]),
        TR: mapPt([1, 0]),
        BL: mapPt([0, 1]),
        BR: mapPt([1, 1]),
        tAB: mapPt(tAB),
        tBC: mapPt(tBC),
        tCE: mapPt(tCE),
        bAD: mapPt(bAD),
        bDE: mapPt(bDE),
        J0: mapPt(J0),
        J1: mapPt(J1),
        J2: mapPt(J2),
      };

      const depth = Math.max(6, 13 * S);
      const bevel = Math.max(1.2, 2.6 * S);
      const cornerRadius = Math.max(8, 20 * S);
      const halfGap = Math.max(3.5, 7 * S);

      for (const piece of pieces) {
        let poly: Vec2[];
        if (piece.isNav) {
          const hw = blockW / 2;
          const hh = navH / 2;
          poly = [
            [-hw, navCenterY + hh],
            [hw, navCenterY + hh],
            [hw, navCenterY - hh],
            [-hw, navCenterY - hh],
          ];
        } else {
          const spec = CELL_SPECS.find((c) => c.id === piece.id)!;
          poly = insetPolygon(spec.getPoints(pts), halfGap);
        }

        const shape = buildRoundedShape(poly, cornerRadius);
        piece.glassMesh.geometry.dispose();
        piece.glassMesh.geometry = new THREE.ExtrudeGeometry(shape, {
          depth,
          bevelEnabled: true,
          bevelThickness: bevel,
          bevelSize: bevel,
          bevelSegments: 3,
        });
        piece.glassMesh.geometry.translate(0, 0, -depth);

        // Top face ShapeGeometry with UVs mapped directly to original page coordinates
        const faceGeo = new THREE.ShapeGeometry(shape, 10);
        const posAttr = faceGeo.attributes.position;
        const uvs = new Float32Array(posAttr.count * 2);
        for (let i = 0; i < posAttr.count; i++) {
          const x = posAttr.getX(i);
          const y = posAttr.getY(i);
          const u = (x + blockW / 2) / blockW;
          const v = piece.isNav
            ? (y - (navCenterY - navH / 2)) / navH
            : (y - (panelTopY - panelH)) / panelH;
          uvs[i * 2] = u;
          uvs[i * 2 + 1] = v;
        }
        faceGeo.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
        faceGeo.translate(0, 0, bevel + 0.35);

        piece.faceMesh.geometry.dispose();
        piece.faceMesh.geometry = faceGeo;
      }
    };

    let lastRebuild = 0;
    let lastTime = performance.now() / 1000;
    let smoothTiltX = 0;
    let smoothTiltY = 0;
    let rafId = 0;

    const animate = () => {
      rafId = window.requestAnimationFrame(animate);
      const now = performance.now() / 1000;
      const dt = Math.min(now - lastTime, 0.05);
      lastTime = now;

      // Rebuild live breathing cut pattern ~45x/s
      if (now - lastRebuild > 1 / 45 && transitionMode !== "shattered") {
        rebuildGeometry(now);
        lastRebuild = now;
      }

      // Smooth cursor glow fade
      const targetHoverAlpha = pointerInside && !shatteredRef.current ? 1 : 0;
      glowUniforms.uHoverAlpha.value +=
        (targetHoverAlpha - glowUniforms.uHoverAlpha.value) * Math.min(1, dt * 8);

      // Global slab tilt toward cursor
      const targetRotY = pointerInside
        ? THREE.MathUtils.degToRad(pointerNdc.x * 7 - 1.2)
        : THREE.MathUtils.degToRad(-1.2);
      const targetRotX = pointerInside
        ? THREE.MathUtils.degToRad(-pointerNdc.y * 5.5 + 0.8)
        : THREE.MathUtils.degToRad(0.8);
      const tiltLerp = 1 - Math.exp(-dt / 0.3);
      smoothTiltX += (targetRotX - smoothTiltX) * tiltLerp;
      smoothTiltY += (targetRotY - smoothTiltY) * tiltLerp;
      rootGroup.rotation.set(smoothTiltX, smoothTiltY, 0);

      // Raycast hover when idle
      if (pointerInside && transitionMode === "idle") {
        raycaster.setFromCamera(pointerNdc, camera);
        const hits = raycaster.intersectObjects(
          pieces.map((p) => p.glassMesh),
          false
        );
        hoveredPieceId =
          hits.length > 0 ? (hits[0].object.userData.pieceId as string) : null;
      } else {
        hoveredPieceId = null;
      }

      // Update each shard spring + shatter/fly-in animation
      const elapsed = now - transitionStart;
      const k = 170;
      const c = 19;

      for (const piece of pieces) {
        const isHovered = piece.id === hoveredPieceId;
        const targetZ = isHovered ? (piece.isNav ? 32 * S : 50 * S) : 0;
        const targetRx = isHovered ? THREE.MathUtils.clamp(-pointerNdc.y * 0.24, -0.24, 0.24) : 0;
        const targetRy = isHovered ? THREE.MathUtils.clamp(pointerNdc.x * 0.24, -0.24, 0.24) : 0;

        piece.zVel += ((targetZ - piece.zSpring) * k - piece.zVel * c) * dt;
        piece.zSpring += piece.zVel * dt;
        piece.rxVel += ((targetRx - piece.rxSpring) * k - piece.rxVel * c) * dt;
        piece.rxSpring += piece.rxVel * dt;
        piece.ryVel += ((targetRy - piece.rySpring) * k - piece.ryVel * c) * dt;
        piece.rySpring += piece.ryVel * dt;

        // Hover iridescence & envMapIntensity boost
        const targetIrid = isHovered ? 1.0 : 0.55;
        const targetEnv = isHovered ? 1.9 : 1.0;
        piece.material.iridescence += (targetIrid - piece.material.iridescence) * Math.min(1, dt * 10);
        piece.material.envMapIntensity += (targetEnv - piece.material.envMapIntensity) * Math.min(1, dt * 10);

        if (transitionMode === "shatter" || transitionMode === "shattered") {
          const localT = THREE.MathUtils.clamp((elapsed - piece.stagger) / 0.72, 0, 1);
          const e = easeInCubic(localT);
          piece.group.position.set(
            piece.shatterDir.x * e,
            piece.shatterDir.y * e - 260 * e * e,
            piece.shatterDir.z * e * S + piece.zSpring
          );
          piece.group.quaternion.setFromAxisAngle(
            piece.shatterAxis,
            piece.shatterSpin * e
          );
          piece.group.visible = localT < 0.99;
        } else if (transitionMode === "reassemble" || transitionMode === "flyIn") {
          const localT = THREE.MathUtils.clamp((elapsed - piece.stagger) / 0.72, 0, 1);
          const inv = 1 - easeOutBack(localT);
          piece.group.visible = true;
          piece.group.position.set(
            piece.shatterDir.x * inv,
            piece.shatterDir.y * inv,
            piece.shatterDir.z * inv * S + piece.zSpring
          );
          piece.group.quaternion.setFromAxisAngle(
            piece.shatterAxis,
            piece.shatterSpin * inv
          );
        } else {
          piece.group.visible = true;
          piece.group.position.set(0, 0, piece.zSpring);
          piece.group.rotation.set(piece.rxSpring, piece.rySpring, 0);
        }
      }

      if (transitionMode === "shatter" && elapsed > 0.95) {
        transitionMode = "shattered";
      } else if (
        (transitionMode === "reassemble" || transitionMode === "flyIn") &&
        elapsed > 0.95
      ) {
        transitionMode = "idle";
      }

      // Floating 3D "<- Back" glass sliver animation
      const showSliver =
        transitionMode === "shattered" ||
        (transitionMode === "shatter" && elapsed > 0.3);
      const targetSliverScale = showSliver ? 1 : 0.001;
      const nextScale =
        backSliverMesh.scale.x +
        (targetSliverScale - backSliverMesh.scale.x) * Math.min(1, dt * 10);
      backSliverMesh.scale.setScalar(nextScale);
      backSliverMesh.visible = nextScale > 0.02;
      if (backSliverMesh.visible) {
        const wobbleX = Math.sin(now * 2.1) * 0.035;
        const wobbleY = Math.cos(now * 1.7) * 0.035;
        backSliverMesh.rotation.set(
          0.08 + wobbleX + (pointerInside ? -pointerNdc.y * 0.1 : 0),
          -0.16 + wobbleY + (pointerInside ? pointerNdc.x * 0.1 : 0),
          0
        );
      }

      renderer.render(scene, camera);
    };

    rebuildGeometry(0);
    rafId = window.requestAnimationFrame(animate);

    return () => {
      window.cancelAnimationFrame(rafId);
      ro.disconnect();
      renderer.domElement.removeEventListener("pointermove", onPointerMove);
      renderer.domElement.removeEventListener("pointerleave", onPointerLeave);
      for (const p of pieces) {
        p.glassMesh.geometry.dispose();
        p.faceMesh.geometry.dispose();
        p.material.dispose();
      }
      backSliverMesh.geometry.dispose();
      backSliverMat.dispose();
      panelFaceMat.dispose();
      navFaceMat.dispose();
      panelTex.dispose();
      navTex.dispose();
      envTex.dispose();
      pmrem.dispose();
      renderer.dispose();
    };
  }, [repoName]);

  return (
    <div className="relative h-[380px] w-full overflow-hidden rounded-[22px] border border-white/10 bg-[#050507] shadow-[0_24px_64px_rgba(0,0,0,0.55)] sm:h-[430px]">
      {/* WebGL Smoked-Glass Canvas */}
      {webglReady ? (
        <div ref={containerRef} className="absolute inset-0 z-0" />
      ) : (
        /* Static Reduced-Motion / No-WebGL Smoked-Glass Fallback */
        <div className="absolute inset-0 z-0 flex flex-col justify-between bg-[#050507] p-6 sm:p-8">
          <div className="flex items-center justify-between rounded-xl border border-white/10 bg-[#17171b]/90 px-4 py-2.5 text-xs text-slate-300">
            <span className="font-heading font-semibold text-white">RepoMind</span>
            <span className="hidden font-mono text-[11px] text-slate-400 sm:inline">
              Hybrid RAG · Graph Context · Citations
            </span>
            <span className="font-mono text-[11px] text-slate-300">
              {repoName || "AI Studio"}
            </span>
          </div>
          <div className="rounded-2xl border border-white/10 bg-[#17171b]/85 p-6 text-left">
            <p className="font-mono text-[10px] tracking-[0.2em] text-white/40">
              GROUNDED CODEBASE INTELLIGENCE
            </p>
            <h2 className="mt-2 font-heading text-3xl font-medium tracking-[-0.04em] text-[#dcdce0] sm:text-5xl">
              Reason
              <br />
              in glass.
            </h2>
            <p className="mt-3 max-w-md text-xs leading-relaxed text-white/55 sm:text-sm">
              Hybrid pgvector + bm25s retrieval, NetworkX graph expansion, and
              verified [E1] source citations in real time.
            </p>
          </div>
        </div>
      )}

      {/* Interactive Hit Layer for Main Glass Panel (when not shattered) */}
      {!shattered ? (
        <div className="pointer-events-none absolute inset-0 z-10 flex flex-col justify-end p-6 sm:p-10">
          <div className="pointer-events-auto mb-4 flex flex-wrap items-center gap-4 pl-2 sm:mb-7 sm:pl-4">
            <button
              type="button"
              onClick={onStartAsking}
              onMouseEnter={() => setCtaHovered(true)}
              onMouseLeave={() => setCtaHovered(false)}
              className={`inline-flex h-9 items-center justify-center rounded-md px-5 text-xs font-semibold transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 ${
                webglReady
                  ? "bg-transparent text-transparent"
                  : ctaHovered
                    ? "bg-[#36d67e] text-[#0a0a0c]"
                    : "bg-[#f1f1f4] text-[#0a0a0c]"
              }`}
              aria-label="Start asking RepoMind AI"
            >
              Start asking
            </button>
            <button
              type="button"
              onClick={() => handleToggleShatter(true)}
              onMouseEnter={() => setLinkHovered(true)}
              onMouseLeave={() => setLinkHovered(false)}
              className={`inline-flex h-9 items-center text-xs font-medium transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70 ${
                webglReady
                  ? "bg-transparent text-transparent"
                  : "text-white/80 hover:text-white hover:underline"
              }`}
              aria-label="How RAG works — shatter glass to view architecture terms"
            >
              How RAG works →
            </button>
          </div>
        </div>
      ) : null}

      {/* Shattered Five-Terms Editorial View + Floating "<- Back" Control */}
      <div
        aria-hidden={!shattered}
        className={`absolute inset-0 z-20 flex flex-col justify-between bg-[#050507]/75 p-5 transition-opacity duration-400 sm:flex-row sm:items-center sm:gap-8 sm:p-8 ${
          shattered
            ? "pointer-events-auto opacity-100 delay-200"
            : "pointer-events-none opacity-0"
        }`}
      >
        {/* Left "<- Back" Sliver Button */}
        <div className="flex shrink-0 items-start sm:w-[28%] sm:justify-center">
          <button
            type="button"
            onClick={() => handleToggleShatter(false)}
            onMouseEnter={() => setBackHovered(true)}
            onMouseLeave={() => setBackHovered(false)}
            className={`rounded-xl border border-white/15 bg-[#17171b]/85 px-4 py-2.5 text-xs font-medium backdrop-blur-md transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-300 ${
              backHovered ? "text-[#b9abff]" : "text-white"
            }`}
          >
            ← Back
          </button>
        </div>

        {/* Right Five-Terms Editorial Column */}
        <div className="max-h-full flex-1 overflow-y-auto pr-1 text-left">
          <h3 className="font-heading text-lg font-semibold tracking-[-0.022em] text-white sm:text-xl">
            RepoMind RAG, in five terms.
          </h3>
          <div className="mt-3 space-y-2.5">
            {FIVE_TERMS.map((item) => (
              <p
                key={item.term}
                className="text-[11.5px] leading-[1.68] text-white/60 sm:text-xs"
              >
                <strong className="font-semibold text-white">
                  {item.term}
                </strong>{" "}
                — {item.body}
              </p>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
