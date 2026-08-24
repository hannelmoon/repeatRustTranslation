fn main() {
    let n = 5;
    'l1: {
        if n < 0 {
            print!("{} is negative", n);
        } else {
            break 'l1 if n > 0 {
                print!("{} is positive", n);
            } else {
                print!("{} is zero", n);
            };
        }
    }
}
