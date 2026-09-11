#![allow(non_camel_case_types)]

type T = i32;

fn test_let_binding() {
    let e: T = 1;
    let x: T = e;

}

fn test_mut_let_binding() {
    let e: T = 1;
    let mut x: T = e;

    x = 2;

}

fn test_assignment() {
    let mut x: T = 1;
    let e: T = 2;


    x = e;


}

fn test_shared_reference() {
    let e: T = 1;
    let y: &T = &e;

}

fn test_mutable_reference() {
    let mut e: T = 1;
    let z: &mut T = &mut e;
    *z = 2;

}

fn test_repeated_mutable_reference_assignment() {
    let mut e1: T = 1;
    let mut e2: T = 2;
    let mut e3: T = 3;

    let mut z: &mut T;
    z = &mut e1;
    z = &mut e2;
    z = &mut e3;
    *z = 4;

}

fn main() {
    test_let_binding();
    test_mut_let_binding();
    test_assignment();
    test_shared_reference();
    test_mutable_reference();
    test_repeated_mutable_reference_assignment();
}
