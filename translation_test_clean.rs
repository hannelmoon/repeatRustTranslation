fn increment(value: &mut i32, amount: i32) -> &mut i32 {
    *value = *value + amount;
    return &mut *value;
}
fn increment_nested(value: &mut &mut i32, amount: i32) {
    **value = **value + amount;
}
fn reference_playground() -> i32 {
    let mut z: &mut i32 = &mut 2;
    let z_result = increment(z, 3);
    *z_result = *z_result + 1;
    let z_value = *z_result;
    let mut w = &mut &mut 4;
    increment_nested(w, 2);
    z_value + 6
}
fn control_flow(seed: i32) -> i32 {
    let mut total = 0;
    let mut index = 0;
    let loop_total = 'outer: loop {
        'l1: {
            if index >= seed {
                break 'outer total;
            } else {
            }
            let adjustment = 'l3: {
                break 'l3 'l2: {
                    if index % 2 == 0 {
                        break 'l2 2;
                    } else {
                        break 'l2 1;
                    }
                };
            };
            if index == 1 {
                index = index + 1;
                break 'l1 ();
            } else {
            }
            total = total + adjustment;
            index = index + 1;
            if total > 12 {
                break 'outer total;
            } else {
            }
        }
    };
    let mut extra = 0;
    'l4: loop {
        'l5: {
            if extra < 3 {
                extra = extra + 1;
                if extra == 2 {
                    break 'l5 ();
                } else {
                }
                total = total + extra;
            } else {
                break 'l4 ();
            }
        }
    }
    let mut __iterator1 = IntoIterator::into_iter([1, 2, 3]);
    'l6: loop {
        'l7: {
            if let Some(value) = __iterator1.next() {
                if value == 2 {
                    break 'l7 ();
                } else {
                }
                total = total + value;
            } else {
                break 'l6 ();
            }
        }
    }
    let matched = 'l8: {
        let __match_value1 = total;
        if let 0 = __match_value1 {
            break 'l8 10;
        } else {
            if let value = __match_value1 {
                if value < 0 {
                    break 'l8 -value;
                } else {
                    if let value = __match_value1 {
                        break 'l8 value + 1;
                    } else {
                        unreachable!()
                    }
                }
            } else {
                if let value = __match_value1 {
                    break 'l8 value + 1;
                } else {
                    unreachable!()
                }
            }
        }
    };
    let nested = 'result: {
        let doubled = matched * 2;
        if doubled > 20 {
            break 'result doubled;
        } else {
            break 'result doubled + 1;
        }
    };
    loop_total + total + nested
}
fn main() {
    let seed = reference_playground();
    let _total = control_flow(seed);
}
