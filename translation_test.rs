
/*fn increment(value: &mut i32, amount: i32) -> &mut i32 {
    *value += amount;
    return &mut *value;
}

fn increment_nested(value: &mut &mut i32, amount: i32) {
    **value += amount;
}

//have to create a var \z1 that holdes value of z ie.2
fn reference_playground() -> i32 {
    let mut z: &mut i32 = &mut 2;
    let z_result = increment(z, 3);
    *z_result += 1;
    let z_value = *z_result;

    let mut w = &mut &mut 4;
    increment_nested(w, 2);

    z_value + 6
}

fn control_flow(seed: i32) -> i32 {
    let mut total = 0;
    let mut index = 0;

    let loop_total = 'outer: loop {
        if index >= seed {
            break 'outer total;
        }

        let adjustment = {
            if index % 2 == 0 {
                2
            } else {
                1
            }
        };

        if index == 1 {
            index += 1;
            continue 'outer;
        }

        total += adjustment;
        index += 1;

        if total > 12 {
            break 'outer total;
        }
    };

    let mut extra = 0;
    while extra < 3 {
        extra += 1;
        if extra == 2 {
            continue;
        }
        total += extra;
    }

    for value in [1, 2, 3] {
        if value == 2 {
            continue;
        }
        total += value;
    }

    let matched = match total {
        0 => 10,
        value if value < 0 => -value,
        value => value + 1,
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
}*/

