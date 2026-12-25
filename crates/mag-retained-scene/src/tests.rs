use super::*;
use std::thread;

fn object(n: u64) -> Result<Rigid> {
    Ok(Rigid {
        mesh: Asset {
            key: n,
            generation: 1,
        },
        material: Asset {
            key: 1,
            generation: n,
        },
        world_from_local: [[n as f32; 4]; 3],
    })
}

#[test]
fn address_reuse_and_late_destruction() -> Result<()> {
    let scene = Mirror::new(1, 2);
    let a = scene.create(Slot(5))?;
    assert_eq!(scene.create(Slot(5)), Err(Error::Occupied));
    let held = scene.refresh(a, || object(1))?;
    let late = scene.begin_write(a)?;
    assert_eq!(scene.unload(&[a])?, 1);
    let b = scene.create(Slot(5))?;
    assert_ne!(a, b);
    scene.refresh(b, || object(2))?;
    assert_eq!(late.finish(), Err(Error::Stale));
    assert_eq!(scene.unload(&[a])?, 0);
    assert_eq!(scene.read_group(&[a]).unwrap_err(), Error::Stale);
    assert_eq!(held.rigid(), &object(1)?);
    assert_eq!(scene.read_group(&[b])?[0].rigid(), &object(2)?);
    Ok(())
}

#[test]
fn unload_during_read_retains_versions_and_budget() -> Result<()> {
    let scene = Mirror::new(2, 2);
    let a = scene.create(Slot(3))?;
    let b = scene.create(Slot(4))?;
    scene.refresh(a, || object(1))?;
    scene.refresh(b, || object(2))?;
    let group = scene.read_group(&[b, a])?;
    let retired = thread::scope(|s| s.spawn(|| scene.unload(&[a, b])).join().unwrap())?;
    assert_eq!(retired, 2);
    assert_eq!(scene.read_group(&[a, b]).unwrap_err(), Error::Stale);
    let c = scene.create(Slot(3))?;
    assert_eq!(scene.refresh(c, || object(3)).unwrap_err(), Error::Capacity);
    assert_eq!(group[0].id(), b);
    assert_eq!(group[1].rigid(), &object(1)?);
    drop(group);
    scene.refresh(c, || object(3))?;
    Ok(())
}

#[test]
fn complete_write_during_copy_rejects_torn_version() -> Result<()> {
    let scene = Mirror::new(1, 1);
    let a = scene.create(Slot(1))?;
    let attempt = scene.refresh(a, || {
        let old = object(1)?;
        thread::scope(|s| s.spawn(|| scene.begin_write(a)?.finish()).join().unwrap())?;
        Ok(old)
    });
    assert_eq!(attempt.unwrap_err(), Error::Changed);
    assert_eq!(scene.read_group(&[a]).unwrap_err(), Error::Dirty);
    let fresh = scene.refresh(a, || object(2))?;
    assert_eq!(fresh.revision(), 1);
    assert_eq!(
        scene.refresh(a, || panic!("clean copy reread"))?.rigid(),
        &object(2)?
    );
    Ok(())
}

#[test]
fn reuse_during_copy_cannot_publish_into_replacement() -> Result<()> {
    let scene = Mirror::new(1, 1);
    let a = scene.create(Slot(9))?;
    let attempt = scene.refresh(a, || {
        scene.unload(&[a])?;
        let b = scene.create(Slot(9))?;
        scene.refresh(b, || object(2))?;
        object(1)
    });
    assert_eq!(attempt.unwrap_err(), Error::Stale);
    Ok(())
}

#[test]
fn in_flight_or_interrupted_writer_blocks_the_whole_group() -> Result<()> {
    let scene = Mirror::new(2, 2);
    let a = scene.create(Slot(3))?;
    let b = scene.create(Slot(4))?;
    scene.refresh(a, || object(1))?;
    assert_eq!(scene.read_group(&[a, b]).unwrap_err(), Error::Dirty);
    let attempt = scene.refresh(b, || {
        let _abandoned = scene.begin_write(b)?;
        assert!(matches!(scene.begin_write(b), Err(Error::Writing)));
        object(2)
    });
    assert_eq!(attempt.unwrap_err(), Error::Writing);
    assert_eq!(scene.read_group(&[a, b]).unwrap_err(), Error::Writing);
    Ok(())
}

#[test]
fn reset_and_capacity_fail_closed() -> Result<()> {
    let old = Mirror::new(1, 1).create(Slot(1))?;
    let scene = Mirror::new(1, 1);
    let id = scene.create(Slot(1))?;
    assert_ne!(old, id);
    assert_eq!(scene.create(Slot(2)), Err(Error::Capacity));
    assert_eq!(scene.unload(&[old])?, 0);
    scene.lock()?.get_mut(&id.slot).unwrap().revision = u64::MAX;
    assert_eq!(scene.begin_write(id)?.finish(), Err(Error::Exhausted));
    assert_eq!(scene.read_group(&[id]).unwrap_err(), Error::Writing);
    Ok(())
}
