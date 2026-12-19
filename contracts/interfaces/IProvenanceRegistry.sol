// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Interface of the article provenance registry
interface IProvenanceRegistry {
    /// @notice Lifecycle of an article. Allowed transitions are enforced by the registry.
    enum ArticleStatus {
        None,
        Registered,
        Scored,
        UnderReview,
        ConfirmedCredible,
        ConfirmedFake,
        Unverified
    }

    /// @notice On-chain record of an article. Text, title and source URL stay off-chain.
    struct Article {
        bytes32 contentHash;
        address publisher;
        uint64 publishedAt;
        ArticleStatus status;
        bytes32 cidDigest;
    }

    /// @notice Returns the article record; reverts if it does not exist.
    function getArticle(uint256 articleId) external view returns (Article memory);

    /// @notice True if an article with this id was registered.
    function articleExists(uint256 articleId) external view returns (bool);

    /// @notice Moves the article to a new status if the transition is allowed.
    function setStatus(uint256 articleId, ArticleStatus status) external;

    /// @notice Changes the reputation of a publisher after a verification round.
    function updateReputation(address publisher, int64 delta) external;
}
