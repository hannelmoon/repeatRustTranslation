//use rand::prelude::*;

struct Dice {
    // dice numbers:
    //     0 (undefined)
    //     1,2,3,4,5,6 (defined number on the dice)
    //     other numbers are invalid
    //number: u8,
}

impl Dice {
    fn roll_dice (&self) -> usize {
        // let mut rng = rand::rng();
        return 1;
            //rng.random_range(1..7);
    }

    fn game (&self, cnt: usize) -> bool {
        let mut seen = [false; 7];

        for i in 0..cnt {
            let dice_num = self.roll_dice ();
            seen[dice_num] = true;
        }
        return seen[6];
    }
}

fn simplefor (my_cnt: usize, f: fn()) {
    for my_index in 0..my_cnt {
        f();
    }
}

fn main() {
    let dice = Dice{};
    let res = dice.game(4);
    println!("{res}");
}

