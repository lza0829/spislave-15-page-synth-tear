// 四档时序实例封装，方便片册厅与试炼切换
module spi_slave_top (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [1:0] mode_sel, // 0:CPOL0CPHA0 1:01 2:10 3:11
    input  wire       cs_n,
    input  wire       sclk,
    input  wire       mosi,
    output wire       miso,
    output wire       busy,
    output wire [7:0] reg_id,
    output wire [7:0] reg_status,
    output wire [7:0] reg_ctrl,
    output wire [7:0] reg_data,
    output wire [7:0] reg_count,
    output wire [7:0] reg_flags,
    output wire [7:0] reg_shadow,
    output wire [7:0] reg_ver
);
    wire miso0, miso1, miso2, miso3;
    wire busy0, busy1, busy2, busy3;
    wire [7:0] id0, st0, ct0, da0, cn0, fl0, sh0, ve0;
    wire [7:0] id1, st1, ct1, da1, cn1, fl1, sh1, ve1;
    wire [7:0] id2, st2, ct2, da2, cn2, fl2, sh2, ve2;
    wire [7:0] id3, st3, ct3, da3, cn3, fl3, sh3, ve3;

    wire en0 = (mode_sel == 2'd0);
    wire en1 = (mode_sel == 2'd1);
    wire en2 = (mode_sel == 2'd2);
    wire en3 = (mode_sel == 2'd3);

    spi_slave #(.CPOL(0), .CPHA(0)) u0 (
        .clk(clk), .rst_n(rst_n),
        .cs_n(cs_n | ~en0), .sclk(sclk), .mosi(mosi),
        .miso(miso0), .busy(busy0),
        .reg_id(id0), .reg_status(st0), .reg_ctrl(ct0), .reg_data(da0),
        .reg_count(cn0), .reg_flags(fl0), .reg_shadow(sh0), .reg_ver(ve0)
    );
    spi_slave #(.CPOL(0), .CPHA(1)) u1 (
        .clk(clk), .rst_n(rst_n),
        .cs_n(cs_n | ~en1), .sclk(sclk), .mosi(mosi),
        .miso(miso1), .busy(busy1),
        .reg_id(id1), .reg_status(st1), .reg_ctrl(ct1), .reg_data(da1),
        .reg_count(cn1), .reg_flags(fl1), .reg_shadow(sh1), .reg_ver(ve1)
    );
    spi_slave #(.CPOL(1), .CPHA(0)) u2 (
        .clk(clk), .rst_n(rst_n),
        .cs_n(cs_n | ~en2), .sclk(sclk), .mosi(mosi),
        .miso(miso2), .busy(busy2),
        .reg_id(id2), .reg_status(st2), .reg_ctrl(ct2), .reg_data(da2),
        .reg_count(cn2), .reg_flags(fl2), .reg_shadow(sh2), .reg_ver(ve2)
    );
    spi_slave #(.CPOL(1), .CPHA(1)) u3 (
        .clk(clk), .rst_n(rst_n),
        .cs_n(cs_n | ~en3), .sclk(sclk), .mosi(mosi),
        .miso(miso3), .busy(busy3),
        .reg_id(id3), .reg_status(st3), .reg_ctrl(ct3), .reg_data(da3),
        .reg_count(cn3), .reg_flags(fl3), .reg_shadow(sh3), .reg_ver(ve3)
    );

    assign miso = en0 ? miso0 : en1 ? miso1 : en2 ? miso2 : miso3;
    assign busy = en0 ? busy0 : en1 ? busy1 : en2 ? busy2 : busy3;
    assign reg_id = en0 ? id0 : en1 ? id1 : en2 ? id2 : id3;
    assign reg_status = en0 ? st0 : en1 ? st1 : en2 ? st2 : st3;
    assign reg_ctrl = en0 ? ct0 : en1 ? ct1 : en2 ? ct2 : ct3;
    assign reg_data = en0 ? da0 : en1 ? da1 : en2 ? da2 : da3;
    assign reg_count = en0 ? cn0 : en1 ? cn1 : en2 ? cn2 : cn3;
    assign reg_flags = en0 ? fl0 : en1 ? fl1 : en2 ? fl2 : fl3;
    assign reg_shadow = en0 ? sh0 : en1 ? sh1 : en2 ? sh2 : sh3;
    assign reg_ver = en0 ? ve0 : en1 ? ve1 : en2 ? ve2 : ve3;
endmodule
