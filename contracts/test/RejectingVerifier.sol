// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IMarket {
    function stake(uint256 articleId, uint8 side) external payable;
    function claimReward(uint256 articleId, uint32 roundId) external;
}

/// @title Test helper: a verifier contract that refuses incoming ETH
contract RejectingVerifier {
    function stake(address market, uint256 articleId, uint8 side) external payable {
        IMarket(market).stake{value: msg.value}(articleId, side);
    }

    function claim(address market, uint256 articleId, uint32 roundId) external {
        IMarket(market).claimReward(articleId, roundId);
    }
}
