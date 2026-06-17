import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, map } from 'rxjs';

export interface TilesetInfo {
  name: string;
  datatype: string;
  filetype: string;
  coordSystem?: string;
  min_pos: [number, number];
  max_pos: [number, number];
  max_width: number;
  min_zoom: number;
  max_zoom: number;
  resolutions: number[];       // cooler: all available resolutions in bp/bin
  bins_per_dimension?: number; // default 256
}

export interface TileData {
  dense: Float32Array;
  dtype: 'float32' | 'float16';
  min_value: number;
  max_value: number;
  tilePos: [number, number];
  zoomLevel: number;
}

export interface ChromEntry {
  name: string;
  size: number;
}

@Injectable({ providedIn: 'root' })
export class HiglassApiService {
  private base = '/hg/api/v1';

  constructor(private http: HttpClient) {}

  getTilesetInfo(uuid: string): Observable<TilesetInfo> {
    return this.http
      .get<Record<string, TilesetInfo>>(`${this.base}/tileset_info/?d=${uuid}`)
      .pipe(map(r => r[uuid]));
  }

  // tileIds: ["z.x.y", ...] — uuid prefix added here
  getTiles(uuid: string, tileIds: string[]): Observable<Record<string, TileData>> {
    const params = tileIds.map(id => `d=${uuid}.${id}`).join('&');
    return this.http
      .get<Record<string, any>>(`${this.base}/tiles/?${params}`)
      .pipe(map(raw => parseTiles(raw)));
  }

  getChromSizes(assembly: string): Observable<ChromEntry[]> {
    return this.http
      .get<{ chromsizes: [string, string][] }>(`${this.base}/chrom-sizes/?id=${assembly}`)
      .pipe(map(r => r.chromsizes.map(([name, size]) => ({ name, size: +size }))));
  }
}

function parseTiles(raw: Record<string, any>): Record<string, TileData> {
  const out: Record<string, TileData> = {};
  for (const [key, val] of Object.entries(raw)) {
    if (!val?.dense) continue;
    const parts = key.split('.');
    out[key] = {
      ...val,
      dense: decodeBase64Float(val.dense, val.dtype ?? 'float32'),
      zoomLevel: +parts[1],
      tilePos: [+parts[2], +parts[3]] as [number, number],
    };
  }
  return out;
}

function decodeBase64Float(b64: string, dtype: string): Float32Array {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  if (dtype === 'float16') return float16ToFloat32(new Uint16Array(bytes.buffer));
  return new Float32Array(bytes.buffer);
}

function float16ToFloat32(u16: Uint16Array): Float32Array {
  const f32 = new Float32Array(u16.length);
  for (let i = 0; i < u16.length; i++) {
    const h = u16[i];
    const s = (h >> 15) ? -1 : 1;
    const e = (h & 0x7c00) >> 10;
    const m = h & 0x03ff;
    if (e === 0) f32[i] = s * 5.96e-8 * m;
    else if (e === 31) f32[i] = m ? NaN : s * Infinity;
    else f32[i] = s * Math.pow(2, e - 15) * (1 + m / 1024);
  }
  return f32;
}
