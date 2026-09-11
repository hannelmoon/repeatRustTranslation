#![allow(non_camel_case_types)]

type T = i32;

// Tests the assignments lowered through a nested mutable reference.
fn test_nested_assignments() {
    let mut e1: T = 1;
    let mut e2: T = 2;
    let e3: T = 3;
    let mut e4: T = 4;

    let mut w: &mut &mut T = &mut &mut e1;
    *w = &mut e2;
    **w = e3;

    let e: &mut &mut T = &mut &mut e4;
    w = e;
}

fn take_value(x: T) {
    let _ = x;
}

fn take_shared(y: &T) {
    let _ = *y;
}

fn take_mut(z: &mut T) {
    *z = *z + 1;
}

fn take_nested(w: &mut &mut T) {
    **w = **w + 1;
}

// Tests the call-argument rewrites for values and references.
fn test_call_arguments() {
    let x: T = 1;
    take_value(x);
    take_shared(&x);

    let mut mutable_x: T = 2;
    take_mut(&mut mutable_x);
    take_nested(&mut &mut mutable_x);

    let y: &T = &x;
    take_shared(y);

    let mut z_value: T = 3;
    let mut z: &mut T = &mut z_value;
    take_mut(z);
    take_value(*z);

    let mut w_value: T = 4;
    let mut w: &mut &mut T = &mut &mut w_value;
    take_nested(w);

    let mut w_value_for_deref: T = 5;
    let mut w_for_deref: &mut &mut T = &mut &mut w_value_for_deref;
    take_mut(*w_for_deref);
    take_value(**w_for_deref);
}

fn main() {
    test_nested_assignments();
    test_call_arguments();
}
