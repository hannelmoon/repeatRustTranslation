fn loop_example() {
    let mut count = 0u32;
    println!("Let's count until infinity!");
    'l1: loop {
        'l2: {
            count = count + 1;
            if count == 3 {
                println!("three");
                break 'l2 ();
            } else {
            }
            println!("{}", count);
            if count == 5 {
                println!("OK, that's enough");
                break 'l1 ();
            } else {
            }
        }
    }
}
