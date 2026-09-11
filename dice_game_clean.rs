struct Dice {}
impl Dice {
    fn roll_dice(&self) -> usize {
        return 1;
    }
    fn game(&self, cnt: usize) -> bool {
        let mut seen = [false; 7];
        let mut __iterator1 = IntoIterator::into_iter(0..cnt);
        'l1: loop {
            'l2: {
                if let Some(i) = __iterator1.next() {
                    let dice_num = self.roll_dice();
                    seen[dice_num] = true;
                } else {
                    break 'l1 ();
                }
            }
        }
        return seen[6];
    }
}
fn simplefor(my_cnt: usize, f: fn()) {
    let mut __iterator2 = IntoIterator::into_iter(0..my_cnt);
    'l3: loop {
        'l4: {
            if let Some(my_index) = __iterator2.next() {
                f();
            } else {
                break 'l3 ();
            }
        }
    }
}
fn main() {
    let dice = Dice {};
    let res = dice.game(4);
    println!("{res}");
}
