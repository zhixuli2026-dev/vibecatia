import type { ExportJob, FaceSide, PlanarFaceReference, Point3 } from "./api";

export type Side = FaceSide;
export type AnalysisFace = Side | PlanarFaceReference;
export type Load = { kind: "force"; side: AnalysisFace; newtons: Point3 } | { kind: "pressure"; side: AnalysisFace; mpa: number };
export type Restraint = { face: AnalysisFace; displacement_mm: [number | null, number | null, number | null] };
export type StaticInput = {
  part_revision: number;
  body: string;
  mesh_size_mm: number;
  material: { young_modulus_mpa: number; poisson_ratio: number; density_kg_m3: number | null };
  fixed: AnalysisFace[];
  loads: Load[];
  restraints?: Restraint[];
};
export type AnalysisMeasurements = {
  nodes: number;
  elements: number;
  fixed_nodes: number;
  constrained_dofs?: number;
  mesh_size_mm: number;
  applied_force_n: Point3;
  volume_mm3: number;
  center_mm: Point3;
  mass_kg: number | null;
  max_displacement_mm: number;
  peak_displacement_vector_mm: Point3;
  peak_displacement_position_mm: Point3;
  max_von_mises_mpa: number;
};
export type AnalysisRun = {
  id: string;
  name: string;
  analysis: StaticInput | ShellInput;
  status: ExportJob["status"];
  error: string | null;
  measurements: AnalysisMeasurements | ShellMeasurements | null;
};
export type ShellInput = Pick<StaticInput, "body"|"part_revision"|"material"|"mesh_size_mm"> & {
  kind:"shell_frequency"; root:AnalysisFace; skin:AnalysisFace; damping_ratio:number; force_n:number;
  start_hz:number; end_hz:number; samples:number; modes:number;
};
export type FrequencyPoint = {hz:number; real_mm:number; imag_mm:number; amplitude_mm:number; phase_deg:number};
export type ShellMeasurements = {kind:"shell_frequency"; nodes:number; elements:number; span_mm:number;
  width_mm:number; thickness_mm:number; deck_sha256:string; flexural_modes:number[]; beam_reference_hz:number[];
  modes:{number:number; frequency_hz:number; flexural:boolean}[]; resonances:FrequencyPoint[]};
export type ShellResult = {input:{analysis:ShellInput};measurements:ShellMeasurements;deck:string;
  mesh:{positions:Point3[];elements:number[][]}; mode_displacements:Point3[][]; sweep:FrequencyPoint[]};
export type SurfaceField = {
  positions: Point3[];
  displacements: Point3[];
  stress_mpa: number[];
  triangles: [number, number, number][];
};
export type FieldDisplay = {
  data: SurfaceField;
  quantity: "displacement" | "stress";
  scale: number;
  maximum: number;
};
