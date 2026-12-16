// Depth-colour step (docs/render-frontend/behavior/depth-as-colour.md): one full-screen
// triangle. Each corner carries its clip position (xy) and the source coordinate it maps to
// (zw), already scaled by the target-to-source size ratio.
struct Corner {
    @builtin(position) position: vec4<f32>,
    @location(0) source: vec2<f32>,
}
@vertex
fn depth_colour_vertex(@location(0) corner: vec4<f32>) -> Corner {
    return Corner(vec4<f32>(corner.xy, 0.0, 1.0), corner.zw);
}
