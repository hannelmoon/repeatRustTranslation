fn bar() -> i32 {
    1
}

fn foo(value: i32) -> i32 {
    value * 2
}

fn main() {
    let doubled = foo(bar());
}
