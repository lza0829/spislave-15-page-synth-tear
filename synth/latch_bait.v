// 综合负例夹具：组合逻辑里对 q 未在所有分支赋值，yosys 必推断锁存。
// 仅用于综合闸红态试炼，不参与任何仿真，不接入 spi_slave_top。
module latch_bait (
    input  wire       clk,
    input  wire       en,
    input  wire [7:0] d,
    output reg  [7:0] q
);
    always @(*) begin
        if (en)
            q = d;
        // en 为低时故意不赋值：推断锁存
    end
endmodule
