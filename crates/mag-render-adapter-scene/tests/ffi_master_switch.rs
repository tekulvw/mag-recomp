//! Every per-frame C entry point of the scene crate refuses and does no work
//! while the adapter core's master switch is off. Its own test process,
//! because the switch is process-wide.
use core::ffi::c_void;
use mag_render_adapter_scene::{
    client_scene_ffi::*,
    cohort_ffi::*,
    cohort_resource_ffi::*,
    producer_sources::*,
    terminal_io_ffi::{
        MAIN_TERMINAL_INPUT_ABI, MainTerminalInput, TERMINAL_DECLINED, TERMINAL_HOST_ABI,
        TerminalHost, detail, mag_render_adapter_main_terminal,
    },
    v212_main_ffi::{
        V212_MAIN_ABI, V212MainInput, V212MainResult, code as main_code,
        mag_render_adapter_v212_inherited_same, mag_render_adapter_v212_main_commit,
        mag_render_adapter_v212_main_import_generations, mag_render_adapter_v212_main_imports,
        mag_render_adapter_v212_main_prepare, mag_render_adapter_v212_main_prepare_with_surfaces,
        mag_render_adapter_v212_main_verify,
    },
    v212_stream_ffi::{
        V212_STREAM_INPUT_ABI, V212RootInputView, V212StreamInput,
        mag_render_adapter_v212_root_input, mag_render_adapter_v212_stream_terminal,
    },
};
use std::sync::atomic::{AtomicUsize, Ordering};

static COPIES: AtomicUsize = AtomicUsize::new(0);

unsafe extern "C" fn counting_copy(_: *mut c_void, _: u32, _: u32, _: *mut u8) -> i32 {
    COPIES.fetch_add(1, Ordering::Relaxed);
    0
}
unsafe extern "C" fn never_resolve(
    _: *mut c_void,
    _: *const mag_render_adapter_scene::v212_main_targets::SurfaceKey,
    _: *mut mag_render_adapter_scene::v212_main_targets::ResolvedSurface,
) -> i32 {
    panic!("no surface is resolved while the switch is off");
}
unsafe extern "C" fn never_submit(_: *mut c_void, _: *const SceneView) -> i32 {
    panic!("no scene is submitted while the switch is off");
}

#[test]
fn every_entry_point_refuses_without_reading_while_the_switch_is_off() {
    if std::env::var_os(mag_render_adapter_core::runtime::ENVIRONMENT).is_some() {
        return; // only meaningful when this process starts with the switch off
    }
    assert_eq!(mag_render_adapter_cohort_vm(7), 1);
    assert_eq!(mag_render_adapter_cohort_decline(7), 1);
    let begin = CohortBegin {
        abi_version: 1,
        struct_bytes: size_of::<CohortBegin>() as u32,
        camera: 0,
        reserved: 0,
        vm: 7,
        invocation: 1,
        owner: 1,
        pass_occurrence: 1,
        execution_update: 1,
        group_counts: [[0; 16]; 4],
    };
    assert_eq!(mag_render_adapter_cohort_begin(begin), 1);
    assert_eq!(
        mag_render_adapter_cohort_item(CohortItemInput::default()),
        1
    );
    assert_eq!(mag_render_adapter_cohort_finish(7, 1), 1);
    assert_eq!(mag_render_adapter_main_original(7, 1, 1, 1, 1, 0), 1);

    let assets = unsafe {
        mag_render_adapter_cohort_assets(
            CohortResourceInput {
                abi_version: 2,
                struct_bytes: size_of::<CohortResourceInput>() as u32,
                vm: 7,
                invocation: 1,
                ..CohortResourceInput::default()
            },
            Some(counting_copy),
            std::ptr::null_mut(),
        )
    };
    assert_eq!((assets.status, assets.reads, assets.bytes), (1, 0, 0));

    let producers = unsafe {
        mag_render_adapter_producer_sources(
            ProducerSourceInput {
                abi_version: 1,
                struct_bytes: size_of::<ProducerSourceInput>() as u32,
                vm: 7,
                source_window: 1,
                ppu_owner: 1,
                execution_update: 1,
                source_toc_address: 0x10000,
                renderer_address: 0x20000,
                bank_arena: 0x20000 + 0x31d0,
                ..ProducerSourceInput::default()
            },
            Some(counting_copy),
            std::ptr::null_mut(),
        )
    };
    assert_eq!(producers, 1);

    let request = SceneRequest {
        abi_version: 1,
        struct_size: size_of::<SceneRequest>() as u32,
        vm: 7,
        invocation: 1,
        owner: 1,
        pass_occurrence: 1,
        engine_update: 1,
        publication: 1,
        camera: 0,
        viewport_scale: 0,
        viewport_offset: 0,
        reserved: 0,
        max_draws: 1,
        reserved1: 0,
        max_bytes: 1024,
    };
    let submitted = unsafe {
        mag_render_adapter_submit_scene(request, Some(never_submit), std::ptr::null_mut())
    };
    assert_eq!(submitted, -1);
    assert_eq!(COPIES.load(Ordering::Relaxed), 0);

    // The terminal entry declines before reading either record: both are
    // complete here, but their callbacks are absent, so any use would fail.
    let host = TerminalHost {
        abi_version: TERMINAL_HOST_ABI,
        struct_bytes: size_of::<TerminalHost>() as u32,
        context: std::ptr::null_mut(),
        read_word: None,
        read_words: None,
        copy_bytes: None,
        write_word: None,
        compare_exchange: None,
        arm_ring: None,
        publish_ring: None,
        publish_put: None,
        watch_ring: None,
    };
    let input = MainTerminalInput {
        abi_version: MAIN_TERMINAL_INPUT_ABI,
        struct_bytes: size_of::<MainTerminalInput>() as u32,
        source_user_address: 0,
        source_pass_address: 0,
        user_record: [0; 160],
        reference_increment_address: 0,
        reference_exchange_address: 0,
        auxiliary_table_address: 0,
        auxiliary_table_count: 0,
        pass_flags: 0,
        step_budget: 1,
        auxiliary_records: std::ptr::null(),
        auxiliary_record_bytes: 0,
        auxiliary_record_count: 0,
    };
    let terminal = unsafe { mag_render_adapter_main_terminal(&input, &host) };
    assert_eq!(
        (terminal.status, terminal.error),
        (TERMINAL_DECLINED, detail::SWITCH_OFF)
    );
    let stream = V212StreamInput {
        abi_version: V212_STREAM_INPUT_ABI,
        struct_bytes: size_of::<V212StreamInput>() as u32,
        kind: 3,
        flags: 0,
        user_block: [0; 0x50],
        chunk_limit: 0,
        wrap_threshold: 0,
        state_limit: 0,
        max_flips: 0,
        job_chain_wake: [0; 2],
        main_counters: [0; 4],
        depth_record_halfword: 0,
        depth_record_word: 0,
        main_tail: [0; 10],
    };
    let stream = unsafe { mag_render_adapter_v212_stream_terminal(&stream, &host) };
    assert_eq!(
        (stream.status, stream.detail),
        (TERMINAL_DECLINED, detail::SWITCH_OFF)
    );
    let mut view = V212RootInputView::default();
    let block = [0u8; 0x50];
    let decoded = unsafe { mag_render_adapter_v212_root_input(3, block.as_ptr(), 0x50, &mut view) };
    assert_eq!(decoded, detail::SWITCH_OFF);
    assert_eq!(view, V212RootInputView::default());

    // The 2.12 Main window reads nothing and keeps nothing.
    let main = V212MainInput {
        abi_version: V212_MAIN_ABI,
        struct_bytes: size_of::<V212MainInput>() as u32,
        ..V212MainInput::default()
    };
    let mut result = V212MainResult::default();
    let prepared = unsafe {
        mag_render_adapter_v212_main_prepare(
            &main,
            Some(counting_copy),
            std::ptr::null_mut(),
            &mut result,
        )
    };
    assert_eq!(prepared, main_code::SWITCH_OFF);
    assert_eq!(result, V212MainResult::default());
    let prepared = unsafe {
        mag_render_adapter_v212_main_prepare_with_surfaces(
            &main,
            Some(counting_copy),
            std::ptr::null_mut(),
            Some(never_resolve),
            std::ptr::null_mut(),
            &mut result,
        )
    };
    assert_eq!(prepared, main_code::SWITCH_OFF);
    assert_eq!(result, V212MainResult::default());
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_imports(1, std::ptr::null_mut(), 0) },
        0
    );
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_import_generations(1, std::ptr::null_mut(), 0) },
        0
    );
    let committed = unsafe {
        mag_render_adapter_v212_main_commit(1, None, std::ptr::null_mut(), std::ptr::null_mut())
    };
    assert_eq!(committed, main_code::SWITCH_OFF);
    let values = [0u32; 4];
    assert_eq!(
        unsafe { mag_render_adapter_v212_main_verify(1, values.as_ptr(), 4) },
        main_code::SWITCH_OFF
    );
    assert_eq!(
        unsafe { mag_render_adapter_v212_inherited_same(values.as_ptr(), values.as_ptr(), 4) },
        main_code::SWITCH_OFF
    );
    assert_eq!(COPIES.load(Ordering::Relaxed), 0);
}
